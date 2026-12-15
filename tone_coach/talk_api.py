from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from typing import Annotated, Any
from urllib.parse import quote

import parselmouth
from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile

from . import phonemes, reference, tutor
from .curriculum import DrillItem, build_item
from .hanzi import hanzi_chars, hanzi_to_numbered
from .pitch import VoiceProfile
from .scenarios import (
    MATCH_THRESHOLD,
    SCENARIO_ITEMS_BY_ID,
    SCENARIOS_BY_ID,
    Scenario,
    get_scenarios,
    hint_kind,
    hint_level,
    match_reply,
    reply_item,
    resolve_next,
    scenario_to_dict,
)
from .uploads import decode, profile_from_form, read_upload, utterance_median_st

router = APIRouter()
logger = logging.getLogger("tone_coach")

ASR_UNAVAILABLE_MESSAGE = "Speech recognition is unavailable. Pick the reply you said."
TUTOR_FAILED_MESSAGE = "The tutor did not answer. Try again."
REFERENCE_TIMEOUT_S = 8.0
MAX_TUTOR_SYLLABLES = 12


def asr_available() -> bool:
    return bool(phonemes.model_status()["available"])


def _audio_url(text: str, voice: str) -> str:
    return f"/api/custom/audio?text={quote(text)}&voice={voice}"


def _with_audio(line: dict[str, Any], voice: str) -> dict[str, Any]:
    return {**line, "audio_url": _audio_url(line["hanzi"], voice)}


def _scenario_payload(scenario: Scenario, voice: str) -> dict[str, Any]:
    data = scenario_to_dict(scenario)
    for turn in data["turns"]:
        turn["npc"] = _with_audio(turn["npc"], voice)
        turn["replies"] = [_with_audio(reply, voice) for reply in turn["replies"]]
    data["closing"] = _with_audio(data["closing"], voice)
    return data


def _reference_payload(item: DrillItem, voice: str, result: dict[str, Any]) -> dict[str, Any]:
    return {
        "item_id": item.id,
        "voice": voice,
        "audio_url": _audio_url(item.hanzi, voice),
        "speaker": result["speaker"],
        "contour_verified": result["contour_verified"],
        "contour_points": result["contour_points"],
        "syllables": result["syllables"],
        "syllable_spans_norm": result["syllable_spans_norm"],
        "overall_score": result["overall_score"],
    }


def _scenario(scenario_id: str) -> Scenario:
    scenario = SCENARIOS_BY_ID.get(scenario_id)
    if scenario is None:
        raise HTTPException(status_code=404, detail=f"Unknown scenario {scenario_id!r}.")
    return scenario


async def _analyze(
    samples: Any,
    sr: int,
    item: DrillItem,
    profile: VoiceProfile | None,
    recognition: phonemes.Recognition | None = None,
) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(reference.analyze_samples, samples, sr, item, profile, True, recognition)
    except (ValueError, parselmouth.PraatError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


async def _recognize(samples: Any, sr: int) -> phonemes.Recognition | None:
    return await asyncio.to_thread(phonemes.recognize, samples, sr)


@router.get("/api/scenarios")
async def scenarios(voice: str = Query("female")) -> dict[str, Any]:
    voice = reference.resolve_voice(voice)
    return {
        "scenarios": [_scenario_payload(scenario, voice) for scenario in get_scenarios()],
        "match_threshold": MATCH_THRESHOLD,
        "asr_available": asr_available(),
    }


@router.get("/api/scenarios/reference/{item_id}")
async def scenario_reference(item_id: str, voice: str = Query("female")) -> dict[str, Any]:
    item = SCENARIO_ITEMS_BY_ID.get(item_id)
    if item is None:
        raise HTTPException(status_code=404, detail=f"Unknown scenario item {item_id!r}.")
    voice = reference.resolve_voice(voice)
    try:
        result = await reference.reference_analysis(item, voice)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("scenario reference failed for %s/%s: %s", item_id, voice, exc)
        raise HTTPException(status_code=503, detail="Native reference audio is unavailable (TTS unreachable).") from exc
    return _reference_payload(item, voice, result)


@router.post("/api/scenarios/{scenario_id}/turn")
async def scenario_turn(
    scenario_id: str,
    audio: Annotated[UploadFile, File()],
    turn: int = Form(...),
    misses: int = Form(0),
    reply_index: int | None = Form(None),
    f0_low_hz: float | None = Form(None),
    f0_high_hz: float | None = Form(None),
    f0_median_hz: float | None = Form(None),
    voice: str = Form("female"),
    record_history: bool = Form(True),
) -> dict[str, Any]:
    scenario = _scenario(scenario_id)
    if not 0 <= turn < len(scenario.turns):
        raise HTTPException(status_code=422, detail=f"turn must be between 0 and {len(scenario.turns) - 1}.")
    current = scenario.turns[turn]
    if reply_index is not None and not 0 <= reply_index < len(current.replies):
        raise HTTPException(status_code=422, detail=f"reply_index must be between 0 and {len(current.replies) - 1}.")
    profile = profile_from_form(f0_low_hz, f0_high_hz, f0_median_hz)
    voice = reference.resolve_voice(voice)

    samples, sr = await decode(await read_upload(audio))

    transcript: str | None = None
    similarity: float | None = None
    recognition: phonemes.Recognition | None = None
    forced = reply_index is not None
    if reply_index is None:
        if not asr_available():
            return {
                "status": "asr_unavailable",
                "scenario_id": scenario.id,
                "turn": turn,
                "message": ASR_UNAVAILABLE_MESSAGE,
            }
        recognition = await _recognize(samples, sr)
        transcript = recognition.text if recognition else ""
        match = match_reply(transcript, current)
        if not match.matched:
            level = hint_level(misses + 1)
            return {
                "status": "unrecognized",
                "scenario_id": scenario.id,
                "turn": turn,
                "transcript": transcript,
                "similarity": match.similarity,
                "closest_reply_index": match.index,
                "misses": misses + 1,
                "hint_level": level,
                "hint_kind": hint_kind(level),
            }
        reply_index = match.index
        similarity = match.similarity

    item = reply_item(scenario, turn, reply_index)
    analysis = await _analyze(samples, sr, item, profile, recognition)
    analysis["utterance_median_st"] = utterance_median_st(analysis)
    analysis["mastery_entry"] = None
    analysis["calibration_drift"] = None
    if record_history:
        try:
            recorded = await asyncio.to_thread(
                _storage().record_attempt, item, analysis, analysis["utterance_median_st"]
            )
            analysis["mastery_entry"] = recorded["mastery_entry"]
            analysis["calibration_drift"] = recorded["calibration_drift"]
        except sqlite3.Error as exc:
            logger.warning("could not record attempt for %s: %s", item.id, exc)

    reference_payload: dict[str, Any] | None = None
    analysis["reference_contour_points"] = None
    try:
        ref = await asyncio.wait_for(reference.reference_analysis(item, voice), timeout=REFERENCE_TIMEOUT_S)
        reference_payload = _reference_payload(item, voice, ref)
        analysis["reference_contour_points"] = ref["contour_points"]
    except Exception as exc:
        logger.info("reference unavailable for %s: %s", item.id, exc)

    next_turn = resolve_next(scenario, turn, current.replies[reply_index])
    data = _scenario_payload(scenario, voice)
    if next_turn is None:
        npc, cue = data["closing"], None
    else:
        npc, cue = data["turns"][next_turn]["npc"], scenario.turns[next_turn].cue
    return {
        "status": "matched",
        "scenario_id": scenario.id,
        "turn": turn,
        "transcript": transcript,
        "similarity": similarity,
        "forced": forced,
        "reply_index": reply_index,
        "item": item.to_dict(),
        "analysis": analysis,
        "reference": reference_payload,
        "next_turn": next_turn,
        "npc": npc,
        "cue": cue,
        "done": next_turn is None,
    }


def _storage() -> Any:
    from .server import get_storage

    return get_storage()


@router.get("/api/tutor/status")
async def tutor_status() -> dict[str, Any]:
    return tutor.status(asr_available())


@router.post("/api/tutor/turn")
async def tutor_turn(
    audio: Annotated[UploadFile, File()],
    scenario_id: str = Form(...),
    turn: int = Form(0),
    history: str = Form("[]"),
    f0_low_hz: float | None = Form(None),
    f0_high_hz: float | None = Form(None),
    f0_median_hz: float | None = Form(None),
    voice: str = Form("female"),
) -> dict[str, Any]:
    state = tutor.status(asr_available())
    if not state["available"]:
        raise HTTPException(status_code=503, detail=f"Free talk is unavailable: {state['reason']}.")
    scenario = _scenario(scenario_id)
    if turn < 0:
        raise HTTPException(status_code=422, detail="turn must not be negative.")
    try:
        parsed_history = tutor.clean_history(json.loads(history))
    except ValueError:
        parsed_history = []
    profile = profile_from_form(f0_low_hz, f0_high_hz, f0_median_hz)
    voice = reference.resolve_voice(voice)

    samples, sr = await decode(await read_upload(audio))
    recognition = await _recognize(samples, sr)
    transcript = recognition.text if recognition else ""
    chars = "".join(hanzi_chars(transcript))
    if not chars:
        return {"status": "unrecognized", "transcript": ""}
    if len(chars) > MAX_TUTOR_SYLLABLES:
        return {"status": "too_long", "transcript": transcript}

    item = build_item("tutor", "custom", chars, " ".join(hanzi_to_numbered(chars)), "Free talk")
    analysis = await _analyze(samples, sr, item, profile, recognition)
    analysis["utterance_median_st"] = utterance_median_st(analysis)
    measured = tutor.measured_syllables(analysis)
    try:
        tutor.limiter.acquire()
    except tutor.RateLimited as exc:
        raise HTTPException(
            status_code=429, detail=exc.message, headers={"Retry-After": str(exc.retry_after_s)}
        ) from exc
    try:
        answer = await tutor.reply(scenario, turn, parsed_history, transcript, measured)
    except tutor.TutorError as exc:
        logger.warning("tutor failed: %s", exc)
        raise HTTPException(status_code=502, detail=TUTOR_FAILED_MESSAGE) from exc
    return {
        "status": "ok",
        "transcript": transcript,
        "item": item.to_dict(),
        "analysis": analysis,
        "reply": {
            "hanzi": answer.hanzi,
            "pinyin": answer.pinyin,
            "gloss": answer.gloss,
            "pinyin_source": answer.pinyin_source,
            "audio_url": _audio_url(answer.hanzi, voice),
        },
        "correction": answer.correction,
        "model": tutor.model_name(),
    }
