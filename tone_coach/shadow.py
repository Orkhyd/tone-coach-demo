from __future__ import annotations

import asyncio
import logging
import math
from typing import Annotated, Any

import parselmouth
from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from . import reference
from .audio_io import load_wav_file
from .curriculum import CURRICULUM_BY_ID, DrillItem
from .reference import analyze_samples, resolve_voice, tts_wav
from .reference_quality import reference_issues, screened_points
from .uploads import decode, profile_from_form, read_upload, require_finite

router = APIRouter()
logger = logging.getLogger("tone_coach")

MODES = ("overlap", "echo")
MIN_SHADOW_SYLLABLES = 5
MAX_LEAD_MS = 5000.0

SHARE_RUSHED_BELOW = 0.75
SHARE_DRAGGED_ABOVE = 1.3
PAUSE_MIN_MS = 120.0
PAUSE_TOLERANCE_MS = 120.0
TEMPO_SLOWER_BELOW = 0.88
TEMPO_FASTER_ABOVE = 1.12
SHARE_ZERO_RATIO = 2.0
PAUSE_PENALTY = 8.0
TEMPO_PENALTY_MAX = 25.0
RATIO_FLOOR_MS = 1.0

_native_cache: dict[tuple[str, str], dict[str, Any]] = {}
_native_locks: dict[tuple[str, str], asyncio.Lock] = {}


def clear_native_cache() -> None:
    _native_cache.clear()
    _native_locks.clear()


def shadow_eligible(item: DrillItem) -> bool:
    return item.category == "pack" or len(item.syllables) >= MIN_SHADOW_SYLLABLES


def _ms(syllable: dict[str, Any]) -> float:
    return max(RATIO_FLOOR_MS, float(syllable["duration_ms"]))


def _gap_ms(syllables: list[dict[str, Any]], index: int) -> float:
    return max(0.0, (float(syllables[index + 1]["start_s"]) - float(syllables[index]["end_s"])) * 1000.0)


def _speech_s(syllables: list[dict[str, Any]]) -> float:
    return max(1e-3, float(syllables[-1]["end_s"]) - float(syllables[0]["start_s"]))


def share_verdict(share_ratio: float) -> str:
    if share_ratio < SHARE_RUSHED_BELOW:
        return "rushed"
    if share_ratio > SHARE_DRAGGED_ABOVE:
        return "dragged"
    return "even"


def syllable_rhythm(user: list[dict[str, Any]], native: list[dict[str, Any]]) -> list[dict[str, Any]]:
    count = min(len(user), len(native))
    user_total = sum(_ms(s) for s in user[:count])
    native_total = sum(_ms(s) for s in native[:count])
    rows: list[dict[str, Any]] = []
    for index in range(count):
        user_ms = _ms(user[index])
        native_ms = _ms(native[index])
        share_ratio = (user_ms / user_total) / (native_ms / native_total)
        rows.append(
            {
                "index": index,
                "hanzi": user[index].get("hanzi") or native[index].get("hanzi") or "",
                "pinyin": user[index].get("pinyin_spoken") or native[index].get("pinyin_spoken") or "",
                "user_ms": round(user_ms, 1),
                "native_ms": round(native_ms, 1),
                "ratio": round(user_ms / native_ms, 3),
                "share_ratio": round(share_ratio, 3),
                "verdict": share_verdict(share_ratio),
            }
        )
    return rows


def pause_rhythm(user: list[dict[str, Any]], native: list[dict[str, Any]]) -> list[dict[str, Any]]:
    count = min(len(user), len(native))
    rows: list[dict[str, Any]] = []
    for index in range(count - 1):
        user_ms = _gap_ms(user, index)
        native_ms = _gap_ms(native, index)
        if max(user_ms, native_ms) < PAUSE_MIN_MS:
            continue
        if user_ms - native_ms > PAUSE_TOLERANCE_MS:
            verdict = "extra"
        elif native_ms - user_ms > PAUSE_TOLERANCE_MS:
            verdict = "missing"
        else:
            verdict = "matched"
        rows.append(
            {"after_index": index, "user_ms": round(user_ms, 1), "native_ms": round(native_ms, 1), "verdict": verdict}
        )
    return rows


def tempo_rhythm(user: list[dict[str, Any]], native: list[dict[str, Any]]) -> dict[str, Any]:
    count = min(len(user), len(native))
    user_rate = count / _speech_s(user[:count])
    native_rate = count / _speech_s(native[:count])
    ratio = user_rate / native_rate
    verdict = "slower" if ratio < TEMPO_SLOWER_BELOW else "faster" if ratio > TEMPO_FASTER_ABOVE else "matched"
    return {
        "user_syll_per_s": round(user_rate, 2),
        "native_syll_per_s": round(native_rate, 2),
        "ratio": round(ratio, 3),
        "verdict": verdict,
    }


def onset_lag_ms(
    mode: str, lead_ms: float | None, user: list[dict[str, Any]], native: list[dict[str, Any]]
) -> float | None:
    if mode != "overlap" or not user or not native:
        return None
    lead = min(MAX_LEAD_MS, max(0.0, lead_ms or 0.0))
    return round(float(user[0]["start_s"]) * 1000.0 - lead - float(native[0]["start_s"]) * 1000.0, 1)


def rhythm_score(syllables: list[dict[str, Any]], pauses: list[dict[str, Any]], tempo: dict[str, Any]) -> int:
    if not syllables:
        return 0
    span = math.log(SHARE_ZERO_RATIO)
    fit = sum(max(0.0, 1.0 - abs(math.log(max(1e-3, row["share_ratio"]))) / span) for row in syllables) / len(syllables)
    pause_cost = PAUSE_PENALTY * sum(1 for pause in pauses if pause["verdict"] != "matched")
    tempo_cost = TEMPO_PENALTY_MAX * min(1.0, abs(math.log(max(1e-3, tempo["ratio"]))) / span)
    return int(round(max(0.0, min(100.0, 100.0 * fit - pause_cost - tempo_cost))))


def _percent(value: float) -> int:
    return int(round(value * 100.0))


def rhythm_summary(
    syllables: list[dict[str, Any]], pauses: list[dict[str, Any]], tempo: dict[str, Any], lag: float | None
) -> str:
    flagged = [row for row in syllables if row["verdict"] != "even"]
    flagged_pauses = [pause for pause in pauses if pause["verdict"] != "matched"]
    parts: list[str] = []
    if flagged:
        worst = max(flagged, key=lambda row: abs(math.log(max(1e-3, row["share_ratio"]))))
        direction = "dragged" if worst["verdict"] == "dragged" else "rushed"
        parts.append(
            f"syllable {worst['index'] + 1} ({worst['pinyin']}) was {direction}: it took "
            f"{worst['share_ratio']:.1f}x its share of the phrase in the native take"
        )
    if flagged_pauses:
        pause = max(flagged_pauses, key=lambda p: abs(p["user_ms"] - p["native_ms"]))
        if pause["verdict"] == "extra":
            parts.append(
                f"you paused {int(pause['user_ms'])} ms after syllable {pause['after_index'] + 1}, the native voice {int(pause['native_ms'])} ms"
            )
        else:
            parts.append(
                f"you ran through the {int(pause['native_ms'])} ms pause after syllable {pause['after_index'] + 1}"
            )
    if tempo["verdict"] != "matched":
        parts.append(f"overall you were {abs(_percent(tempo['ratio']) - 100)}% {tempo['verdict']} than the native take")
    if lag is not None and abs(lag) >= 2 * PAUSE_TOLERANCE_MS:
        parts.append(f"you came in {int(abs(lag))} ms {'late' if lag > 0 else 'early'}")
    if not parts:
        return "Your rhythm follows the native take: syllable lengths, pauses and tempo all match."
    sentence = "; ".join(parts)
    return sentence[0].upper() + sentence[1:] + "."


def build_warp(user_spans: list[dict[str, float]], native_spans: list[dict[str, float]]) -> list[tuple[float, float]]:
    knots: list[tuple[float, float]] = [(0.0, 0.0)]
    for user_span, native_span in zip(user_spans, native_spans, strict=False):
        knots.append((float(user_span["start"]), float(native_span["start"])))
        knots.append((float(user_span["end"]), float(native_span["end"])))
    knots.append((1.0, 1.0))
    cleaned: list[tuple[float, float]] = []
    for x, y in knots:
        if cleaned:
            x = max(x, cleaned[-1][0])
            y = max(y, cleaned[-1][1])
        cleaned.append((x, y))
    return cleaned


def apply_warp(knots: list[tuple[float, float]], x: float) -> float:
    if x <= knots[0][0]:
        return knots[0][1]
    for (x0, y0), (x1, y1) in zip(knots, knots[1:], strict=False):
        if x <= x1:
            return y1 if x1 == x0 else y0 + (x - x0) / (x1 - x0) * (y1 - y0)
    return knots[-1][1]


def warp_points(
    points: list[dict[str, Any]], user_spans: list[dict[str, float]], native_spans: list[dict[str, float]]
) -> list[dict[str, Any]]:
    if len(user_spans) != len(native_spans) or not user_spans:
        return [{"t": p["t"], "chao": p["chao"]} for p in points]
    knots = build_warp(user_spans, native_spans)
    return [{"t": round(apply_warp(knots, float(p["t"])), 4), "chao": p["chao"]} for p in points]


def build_rhythm(user: dict[str, Any], native: dict[str, Any], mode: str, lead_ms: float | None) -> dict[str, Any]:
    user_syllables = user["syllables"]
    native_syllables = native["syllables"]
    syllables = syllable_rhythm(user_syllables, native_syllables)
    pauses = pause_rhythm(user_syllables, native_syllables)
    tempo = tempo_rhythm(user_syllables, native_syllables)
    lag = onset_lag_ms(mode, lead_ms, user_syllables, native_syllables)
    return {
        "syllables": syllables,
        "pauses": pauses,
        "tempo": tempo,
        "onset_lag_ms": lag,
        "rhythm_score": rhythm_score(syllables, pauses, tempo),
        "summary": rhythm_summary(syllables, pauses, tempo, lag),
    }


def native_view(analysis: dict[str, Any]) -> dict[str, Any]:
    return {
        "syllables": [
            {
                "index": s["index"],
                "hanzi": s["hanzi"],
                "pinyin": s["pinyin_spoken"],
                "start_s": s["start_s"],
                "end_s": s["end_s"],
                "duration_ms": s["duration_ms"],
                "contour_chao": s["contour_chao"],
            }
            for s in analysis["syllables"]
        ],
        "contour_points": analysis["contour_points"],
        "speech_duration_ms": analysis["speech_duration_ms"],
    }


def build_overlay(user: dict[str, Any], native: dict[str, Any]) -> dict[str, Any]:
    native_spans = native["syllable_spans_norm"]
    return {
        "native_spans": native_spans,
        "native_points": [{"t": p["t"], "chao": p["chao"]} for p in native["contour_points"]],
        "user_points": warp_points(user["contour_points"], user["syllable_spans_norm"], native_spans),
    }


async def native_analysis(item: DrillItem, voice: str) -> dict[str, Any]:
    key = (item.id, voice)
    cached = _native_cache.get(key)
    if cached is not None:
        return cached
    lock = _native_locks.setdefault(key, asyncio.Lock())
    async with lock:
        cached = _native_cache.get(key)
        if cached is not None:
            return cached
        profile = await reference.reference_profile(voice)
        path = await tts_wav(item.hanzi, voice)
        samples, sr = load_wav_file(path)
        result = await asyncio.to_thread(analyze_samples, samples, sr, item, profile, True)
        issues = reference_issues(item.spoken_tones, result["syllables"])
        result["contour_points"] = screened_points(result, issues)
        _native_cache[key] = result
        return result


@router.post("/api/shadow/{item_id}")
async def shadow(
    item_id: str,
    audio: Annotated[UploadFile, File()],
    voice: str = Form("female"),
    mode: str = Form("overlap"),
    lead_ms: float | None = Form(None),
    f0_low_hz: float | None = Form(None),
    f0_high_hz: float | None = Form(None),
    f0_median_hz: float | None = Form(None),
) -> dict[str, Any]:
    item = CURRICULUM_BY_ID.get(item_id)
    if item is None:
        raise HTTPException(status_code=404, detail=f"Unknown drill item {item_id!r}.")
    if not shadow_eligible(item):
        raise HTTPException(
            status_code=422,
            detail=f"Shadowing needs a phrase of at least {MIN_SHADOW_SYLLABLES} syllables or a pack item; {item.hanzi} is too short.",
        )
    if mode not in MODES:
        raise HTTPException(status_code=422, detail=f"mode must be one of {', '.join(MODES)}.")
    voice = resolve_voice(voice)

    require_finite(lead_ms=lead_ms)
    profile = profile_from_form(f0_low_hz, f0_high_hz, f0_median_hz)
    samples, sr = await decode(await read_upload(audio))

    try:
        native = await native_analysis(item, voice)
    except Exception as exc:
        logger.warning("shadow native reference failed for %s/%s: %s", item_id, voice, exc)
        raise HTTPException(status_code=503, detail="Native reference audio is unavailable (TTS unreachable).") from exc

    try:
        user = await asyncio.to_thread(analyze_samples, samples, sr, item, profile, True)
    except (ValueError, parselmouth.PraatError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return {
        "item_id": item.id,
        "voice": voice,
        "mode": mode,
        "lead_ms": lead_ms if mode == "overlap" else None,
        "audio_url": f"/api/reference-audio/{item.id}?voice={voice}",
        "user": user,
        "native": native_view(native),
        "overlay": build_overlay(user, native),
        "rhythm": build_rhythm(user, native, mode, lead_ms),
    }
