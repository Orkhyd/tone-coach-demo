from __future__ import annotations

import json
import zipfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import parselmouth

from .audio_io import decode_audio_to_wav_bytes
from .curriculum import CURRICULUM_BY_ID
from .reference import analyze_samples
from .uploads import MAX_AUDIO_SECONDS, profile_from_form

TONES = (1, 2, 3, 4, 5)
RATING_SPLITS = ("same", "unsure", "different")
LENGTH_SPLITS = ("1", "2-4", "5+")
HEADLINE_RATING = "same"
MANIFEST_NAME = "manifest.json"


@dataclass(frozen=True)
class TakeRow:
    prompt_id: str
    self_rating: str
    truth: tuple[int, ...]
    target: tuple[int, ...]
    detected: tuple[int, ...]
    unsure: tuple[bool, ...]


@dataclass(frozen=True)
class RawTake:
    record: dict[str, Any]
    audio: bytes


def length_bucket(syllables: int) -> str:
    if syllables <= 1:
        return "1"
    return "2-4" if syllables <= 4 else "5+"


def _rate(hits: int, total: int) -> float | None:
    return hits / total if total else None


def compute_metrics(rows: Sequence[TakeRow]) -> dict[str, Any]:
    total = unsure = correct = checked = 0
    error_flagged = error_total = ok_flagged = ok_total = 0
    confusion = {str(t): {str(d): 0 for d in TONES} for t in TONES}
    for row in rows:
        for truth, target, detected, abstained in zip(row.truth, row.target, row.detected, row.unsure, strict=True):
            total += 1
            if abstained:
                unsure += 1
                continue
            checked += 1
            correct += detected == truth
            if str(truth) in confusion and str(detected) in confusion[str(truth)]:
                confusion[str(truth)][str(detected)] += 1
            flagged = detected != target
            if truth != target:
                error_total += 1
                error_flagged += flagged
            else:
                ok_total += 1
                ok_flagged += flagged
    return {
        "takes": len(rows),
        "syllables": total,
        "unsure": unsure,
        "unsure_rate": _rate(unsure, total),
        "checked": checked,
        "accuracy": _rate(correct, checked),
        "error_syllables": error_total,
        "error_catch_rate": _rate(error_flagged, error_total),
        "correct_syllables": ok_total,
        "false_alarm_rate": _rate(ok_flagged, ok_total),
        "confusion": confusion,
    }


def build_report(rows: Sequence[TakeRow]) -> dict[str, Any]:
    return {
        "headline": compute_metrics([r for r in rows if r.self_rating == HEADLINE_RATING]),
        "overall": compute_metrics(rows),
        "by_rating": {name: compute_metrics([r for r in rows if r.self_rating == name]) for name in RATING_SPLITS},
        "by_length": {name: compute_metrics([r for r in rows if length_bucket(len(r.truth)) == name]) for name in LENGTH_SPLITS},
    }


def load_takes(source: Path) -> list[RawTake]:
    if source.is_file():
        with zipfile.ZipFile(source) as archive:
            manifest = json.loads(archive.read(MANIFEST_NAME).decode("utf-8"))
            return [RawTake(record, archive.read(record["audio_file"])) for record in manifest["takes"]]
    manifest_path = source / MANIFEST_NAME
    if manifest_path.is_file():
        records = json.loads(manifest_path.read_text(encoding="utf-8"))["takes"]
    else:
        records = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(source.glob("t*.json"))]
    return [RawTake(record, (source / record["audio_file"]).read_bytes()) for record in records]


def analyze_take(take: RawTake) -> TakeRow:
    record = take.record
    item = CURRICULUM_BY_ID[record["scored_item_id"]]
    stored = record.get("voice_profile") or {}
    profile = profile_from_form(stored.get("f0_low_hz"), stored.get("f0_high_hz"), stored.get("f0_median_hz"))
    samples, sr = decode_audio_to_wav_bytes(take.audio, max_seconds=MAX_AUDIO_SECONDS + 1.0)
    result = analyze_samples(samples, sr, item, profile)
    syllables = result["syllables"]
    return TakeRow(
        prompt_id=record["prompt_id"],
        self_rating=record["self_rating"],
        truth=tuple(int(t) for t in record["truth_tones"]),
        target=tuple(int(s["expected_tone"]) for s in syllables),
        detected=tuple(int(s["detected_tone"]) for s in syllables),
        unsure=tuple(bool(s.get("unsure")) for s in syllables),
    )


def analyze_takes(takes: Iterable[RawTake]) -> tuple[list[TakeRow], list[tuple[str, str]]]:
    rows: list[TakeRow] = []
    failures: list[tuple[str, str]] = []
    for take in takes:
        prompt_id = str(take.record.get("prompt_id"))
        try:
            rows.append(analyze_take(take))
        except (ValueError, parselmouth.PraatError, OSError, RuntimeError) as exc:
            failures.append((prompt_id, str(exc)))
    return rows, failures
