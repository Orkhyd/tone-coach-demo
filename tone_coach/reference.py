from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

import numpy as np

from . import phonemes
from .audio_io import VOICES, generate_reference_tts, load_wav_file
from .curriculum import DrillItem
from .pitch import VoiceProfile, calibrate_voice_from_audio, extract_pitch_track
from .scorer import analyze_utterance

ROOT_DIR = Path(__file__).resolve().parent.parent
TTS_CACHE_DIR = Path(os.environ.get("TONE_COACH_CACHE_DIR", str(ROOT_DIR / ".cache" / "tts")))
CALIBRATION_TEXT = "汤，糖，躺，烫。飞机，学校，可以，大家。"
DEFAULT_VOICE = "female"

_profiles: dict[str, VoiceProfile] = {}
_analyses: dict[tuple[str, str], dict[str, Any]] = {}
_locks: dict[str, asyncio.Lock] = {}


def resolve_voice(voice: str | None) -> str:
    return voice if voice in VOICES else DEFAULT_VOICE


def _lock(key: str) -> asyncio.Lock:
    lock = _locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _locks[key] = lock
    return lock


async def tts_wav(text: str, voice: str) -> Path:
    voice = resolve_voice(voice)
    async with _lock(f"tts|{voice}|{text}"):
        return await generate_reference_tts(text, TTS_CACHE_DIR, voice_key=voice)


def analyze_samples(
    samples: np.ndarray,
    sr: int,
    item: DrillItem,
    profile: VoiceProfile | None,
    use_asr: bool = True,
    recognition: phonemes.Recognition | None = None,
) -> dict[str, Any]:
    track = extract_pitch_track(samples, sr, profile)
    if recognition is None and use_asr:
        recognition = phonemes.recognize(samples, sr)
    return analyze_utterance(track, item, profile, recognition)


async def reference_profile(voice: str) -> VoiceProfile:
    voice = resolve_voice(voice)
    cached = _profiles.get(voice)
    if cached is not None:
        return cached
    path = await tts_wav(CALIBRATION_TEXT, voice)
    samples, sr = load_wav_file(path)
    profile = await asyncio.to_thread(calibrate_voice_from_audio, samples, sr)
    _profiles[voice] = profile
    return profile


async def reference_analysis(item: DrillItem, voice: str) -> dict[str, Any]:
    voice = resolve_voice(voice)
    key = (item.id, voice)
    cached = _analyses.get(key)
    if cached is not None:
        return cached
    profile = await reference_profile(voice)
    path = await tts_wav(item.hanzi, voice)
    samples, sr = load_wav_file(path)
    result = await asyncio.to_thread(analyze_samples, samples, sr, item, profile, False)
    _analyses[key] = result
    return result


def clear_caches() -> None:
    _profiles.clear()
    _analyses.clear()
