from __future__ import annotations

import json
import math
import struct
import sys
from functools import lru_cache
from types import SimpleNamespace
from typing import Any

import numpy as np

TARGET_SR = 16000
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_AUDIO_SECONDS = 30.0
HIGHPASS_HZ = 65.0
HIGHPASS_Q = 0.707
IN_SCOPE_CATEGORIES = ("single", "pair", "sandhi", "duel")
NOT_IN_DEMO = "Not in the demo."


class DemoError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def install_praat_shim() -> None:
    from tone_coach import praat_np

    sys.modules["parselmouth"] = praat_np


@lru_cache(maxsize=1)
def _engine() -> Any:
    if "tone_coach.pitch" not in sys.modules:
        install_praat_shim()
    from tone_coach import curriculum, pitch, praat_np, scorer

    return SimpleNamespace(curriculum=curriculum, pitch=pitch, scorer=scorer, praat_error=praat_np.PraatError)


def _warm_clip() -> np.ndarray:
    t = np.arange(int(0.7 * TARGET_SR)) / TARGET_SR
    f0 = 170.0 + 60.0 * t / t[-1]
    phase = 2.0 * math.pi * np.cumsum(f0) / TARGET_SR
    clip = sum(np.sin(h * phase) / h for h in (1, 2, 3, 4)) * np.hanning(len(t))
    return (0.3 * clip / np.max(np.abs(clip))).astype(np.float32)


def warm() -> dict[str, Any]:
    engine = _engine()
    clip = _warm_clip()
    pcm = (clip * 32767.0).astype("<i2").tobytes()
    header = (
        b"RIFF"
        + struct.pack("<I", 36 + len(pcm))
        + b"WAVEfmt "
        + struct.pack("<IHHIIHH", 16, 1, 1, TARGET_SR, TARGET_SR * 2, 2, 16)
    )
    wav = header + b"data" + struct.pack("<I", len(pcm)) + pcm
    try:
        analyze(wav, "pair-2-3")
    except DemoError, ValueError, engine.praat_error:
        pass
    return {"status": 200, "body": {"status": "ok", "items": len(engine.curriculum.CURRICULUM_BY_ID)}}


def parse_wav(raw: bytes) -> tuple[np.ndarray, int]:
    if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise ValueError("not a RIFF/WAVE file")
    fmt: tuple[int, int, int, int] | None = None
    data: bytes | None = None
    pos = 12
    while pos + 8 <= len(raw):
        chunk_id = raw[pos : pos + 4]
        (size,) = struct.unpack_from("<I", raw, pos + 4)
        body = raw[pos + 8 : pos + 8 + size]
        if chunk_id == b"fmt " and len(body) >= 16:
            tag, channels, rate, _, _, bits = struct.unpack_from("<HHIIHH", body, 0)
            fmt = (tag, channels, rate, bits)
        elif chunk_id == b"data":
            data = body
            break
        pos += 8 + size + (size & 1)
    if fmt is None or data is None:
        raise ValueError("missing fmt or data chunk")
    tag, channels, rate, bits = fmt
    if channels < 1 or rate < 1:
        raise ValueError("bad WAV header")
    if tag == 1 and bits == 16:
        usable = len(data) - len(data) % 2
        samples = np.frombuffer(data[:usable], dtype="<i2").astype(np.float32) / 32768.0
    elif tag == 1 and bits == 8:
        samples = (np.frombuffer(data, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif tag == 1 and bits == 24:
        usable = len(data) - len(data) % 3
        packed = np.frombuffer(data[:usable], dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        value = packed[:, 0] | (packed[:, 1] << 8) | (packed[:, 2] << 16)
        value = np.where(value >= 1 << 23, value - (1 << 24), value)
        samples = (value / float(1 << 23)).astype(np.float32)
    elif tag == 1 and bits == 32:
        usable = len(data) - len(data) % 4
        samples = (np.frombuffer(data[:usable], dtype="<i4").astype(np.float64) / 2147483648.0).astype(np.float32)
    elif tag == 3 and bits == 32:
        usable = len(data) - len(data) % 4
        samples = np.frombuffer(data[:usable], dtype="<f4").astype(np.float32)
    else:
        raise ValueError(f"unsupported WAV format {tag}/{bits}")
    if channels > 1:
        frames = len(samples) // channels
        samples = samples[: frames * channels].reshape(frames, channels).mean(axis=1)
    return samples.astype(np.float32), int(rate)


def highpass_coefficients(sr: int, hz: float = HIGHPASS_HZ, q: float = HIGHPASS_Q) -> tuple[np.ndarray, np.ndarray]:
    w0 = 2.0 * math.pi * hz / sr
    alpha = math.sin(w0) / (2.0 * q)
    cos_w0 = math.cos(w0)
    b = np.array([(1.0 + cos_w0) / 2.0, -(1.0 + cos_w0), (1.0 + cos_w0) / 2.0])
    a = np.array([1.0 + alpha, -2.0 * cos_w0, 1.0 - alpha])
    return b / a[0], a / a[0]


def decode_upload(raw: bytes, max_seconds: float = MAX_AUDIO_SECONDS + 1.0) -> tuple[np.ndarray, int]:
    from scipy.signal import lfilter, resample_poly

    samples, sr = parse_wav(raw)
    samples = samples[: int(max_seconds * sr)]
    if len(samples) == 0:
        raise ValueError("no audio frames")
    b, a = highpass_coefficients(sr)
    filtered = lfilter(b, a, samples.astype(np.float64))
    if sr != TARGET_SR:
        divisor = math.gcd(sr, TARGET_SR)
        filtered = resample_poly(filtered, TARGET_SR // divisor, sr // divisor)
    pcm = np.clip(np.trunc(filtered * 32768.0), -32768.0, 32767.0)
    return (pcm / 32768.0).astype(np.float32), TARGET_SR


def decode(raw: bytes) -> tuple[np.ndarray, int]:
    if not raw:
        raise DemoError(422, "The uploaded recording is empty.")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise DemoError(413, f"Recording is too large; keep it under {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
    try:
        samples, sr = decode_upload(raw)
    except Exception as exc:
        raise DemoError(422, "Could not read the recording. Try recording again.") from exc
    if len(samples) / sr > MAX_AUDIO_SECONDS:
        raise DemoError(422, f"Recording is too long; keep it under {MAX_AUDIO_SECONDS:g} seconds.")
    return samples, sr


def _require_finite(**fields: float | None) -> None:
    for name, value in fields.items():
        if value is not None and not math.isfinite(value):
            raise DemoError(422, f"{name} must be a finite number.")


def profile_from_form(low: float | None, high: float | None, median: float | None) -> Any:
    engine = _engine()
    _require_finite(f0_low_hz=low, f0_high_hz=high, f0_median_hz=median)
    if low and high and 40.0 <= low < high <= 1000.0:
        mid = median if median and low <= median <= high else (low * high) ** 0.5
        return engine.pitch.VoiceProfile(f0_low_hz=low, f0_high_hz=high, f0_median_hz=mid, calibrated=True)
    return None


def utterance_median_st(result: dict[str, Any]) -> float | None:
    engine = _engine()
    hz = [p["hz"] for p in result.get("contour_points") or [] if p.get("hz")]
    if not hz:
        return None
    return round(float(np.median(engine.pitch.hz_to_semitones(np.asarray(hz, dtype=float)))), 2)


def _item(engine: Any, item_id: str | None) -> Any:
    if not item_id:
        raise DemoError(422, "Provide item_id, custom_pinyin or custom_hanzi.")
    item = engine.curriculum.CURRICULUM_BY_ID.get(item_id)
    if item is None or item.category not in IN_SCOPE_CATEGORIES:
        raise DemoError(404, NOT_IN_DEMO)
    return item


def analyze(
    raw: bytes,
    item_id: str | None,
    f0_low_hz: float | None = None,
    f0_high_hz: float | None = None,
    f0_median_hz: float | None = None,
) -> dict[str, Any]:
    engine = _engine()
    item = _item(engine, item_id)
    profile = profile_from_form(f0_low_hz, f0_high_hz, f0_median_hz)
    samples, sr = decode(raw)
    try:
        track = engine.pitch.extract_pitch_track(samples, sr, profile)
        result = engine.scorer.analyze_utterance(track, item, profile, None)
    except (ValueError, engine.praat_error) as exc:
        raise DemoError(422, str(exc)) from exc
    result["utterance_median_st"] = utterance_median_st(result)
    result["mastery_entry"] = None
    result["calibration_drift"] = None
    return result


def calibrate(raw: bytes) -> dict[str, Any]:
    engine = _engine()
    samples, sr = decode(raw)
    try:
        profile = engine.pitch.calibrate_voice_from_audio(samples, sr)
    except (ValueError, engine.praat_error) as exc:
        raise DemoError(422, str(exc)) from exc
    body = profile.to_dict()
    body["persisted"] = False
    return body


def _as_bytes(raw: Any) -> bytes:
    if isinstance(raw, (bytes, bytearray)):
        return bytes(raw)
    return bytes(raw.to_py())


def handle(kind: str, raw: Any, fields_json: str) -> str:
    fields = json.loads(fields_json)
    raw = _as_bytes(raw)
    try:
        if kind == "warm":
            reply = warm()
        elif kind == "analyze":
            reply = {
                "status": 200,
                "body": analyze(
                    raw,
                    fields.get("item_id"),
                    _number(fields.get("f0_low_hz")),
                    _number(fields.get("f0_high_hz")),
                    _number(fields.get("f0_median_hz")),
                ),
            }
        elif kind == "calibrate":
            reply = {"status": 200, "body": calibrate(raw)}
        else:
            reply = {"status": 404, "body": {"detail": NOT_IN_DEMO}}
    except DemoError as exc:
        reply = {"status": exc.status, "body": {"detail": exc.detail}}
    return json.dumps(reply, ensure_ascii=False, allow_nan=False)


def _number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise DemoError(422, "Input should be a valid number, unable to parse string as a number.") from exc
