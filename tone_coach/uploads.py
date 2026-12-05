from __future__ import annotations

import asyncio
import math
from typing import Any

import numpy as np
from fastapi import HTTPException, UploadFile

from .audio_io import decode_audio_to_wav_bytes
from .pitch import VoiceProfile, hz_to_semitones

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_AUDIO_SECONDS = 30.0
READ_CHUNK_BYTES = 64 * 1024


async def read_upload(audio: UploadFile) -> bytes:
    limit = MAX_UPLOAD_BYTES
    too_large = HTTPException(status_code=413, detail=f"Recording is too large; keep it under {limit // (1024 * 1024)} MB.")
    if audio.size is not None and audio.size > limit:
        raise too_large
    buffer = bytearray()
    while chunk := await audio.read(READ_CHUNK_BYTES):
        buffer.extend(chunk)
        if len(buffer) > limit:
            raise too_large
    if not buffer:
        raise HTTPException(status_code=422, detail="The uploaded recording is empty.")
    return bytes(buffer)


async def decode(raw: bytes) -> tuple[np.ndarray, int]:
    try:
        samples, sr = await asyncio.to_thread(decode_audio_to_wav_bytes, raw, max_seconds=MAX_AUDIO_SECONDS + 1.0)
    except Exception as exc:
        raise HTTPException(status_code=422, detail="Could not read the recording. Try recording again.") from exc
    if len(samples) / sr > MAX_AUDIO_SECONDS:
        raise HTTPException(status_code=422, detail=f"Recording is too long; keep it under {MAX_AUDIO_SECONDS:g} seconds.")
    return samples, sr


def utterance_median_st(result: dict[str, Any]) -> float | None:
    hz = [p["hz"] for p in result.get("contour_points") or [] if p.get("hz")]
    if not hz:
        return None
    return round(float(np.median(hz_to_semitones(np.asarray(hz, dtype=float)))), 2)


def require_finite(**fields: float | None) -> None:
    for name, value in fields.items():
        if value is not None and not math.isfinite(value):
            raise HTTPException(status_code=422, detail=f"{name} must be a finite number.")


def profile_from_form(low: float | None, high: float | None, median: float | None) -> VoiceProfile | None:
    require_finite(f0_low_hz=low, f0_high_hz=high, f0_median_hz=median)
    if low and high and 40.0 <= low < high <= 1000.0:
        mid = median if median and low <= median <= high else (low * high) ** 0.5
        return VoiceProfile(f0_low_hz=low, f0_high_hz=high, f0_median_hz=mid, calibrated=True)
    return None
