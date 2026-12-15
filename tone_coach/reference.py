from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from . import phonemes
from .audio_io import SYNTH_VOICES, VOICES, generate_reference_tts, load_wav_file
from .curriculum import DrillItem
from .pitch import VoiceProfile, calibrate_voice_from_audio, extract_pitch_track
from .reference_quality import DRILL_CATEGORIES, reference_issues, screened_points
from .scorer import analyze_utterance

ROOT_DIR = Path(__file__).resolve().parent.parent
TTS_CACHE_DIR = Path(os.environ.get("TONE_COACH_CACHE_DIR", str(ROOT_DIR / ".cache" / "tts")))
CALIBRATION_TEXT = "汤，糖，躺，烫。飞机，学校，可以，大家。"
DEFAULT_VOICE = "female"
BACKUPS = {"female": "xiaoyi", "male": "yunyang"}
STUDIO_DIR = ROOT_DIR / "demo" / "voices"
logger = logging.getLogger("tone_coach")


@dataclass(frozen=True)
class Reference:
    path: Path
    speaker: str
    analysis: dict[str, Any]
    issues: dict[int, str]


_profiles: dict[str, VoiceProfile] = {}
_references: dict[tuple[str, str], Reference] = {}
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
    voice = voice if voice in SYNTH_VOICES else DEFAULT_VOICE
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
    voice = voice if voice in SYNTH_VOICES else DEFAULT_VOICE
    cached = _profiles.get(voice)
    if cached is not None:
        return cached
    path = await tts_wav(CALIBRATION_TEXT, voice)
    samples, sr = load_wav_file(path)
    profile = await asyncio.to_thread(calibrate_voice_from_audio, samples, sr)
    _profiles[voice] = profile
    return profile


async def _online(item: DrillItem, voice: str) -> Reference:
    profile = await reference_profile(voice)
    path = await tts_wav(item.hanzi, voice)
    samples, sr = load_wav_file(path)
    result = await asyncio.to_thread(analyze_samples, samples, sr, item, profile, False)
    speaker = SYNTH_VOICES[voice].removeprefix("zh-CN-").removesuffix("Neural")
    return Reference(path, speaker, result, reference_issues(item.spoken_tones, result["syllables"]))


def _studio(item: DrillItem, voice: str) -> Reference:
    speakers = json.loads((STUDIO_DIR / "voices.json").read_bytes())
    for key in (voice, *sorted(speakers.keys() - {voice})):
        path = STUDIO_DIR / key / f"{item.id}.mp3"
        if key not in speakers or not path.is_file():
            continue
        data = json.loads(path.with_suffix(".json").read_bytes())
        if not reference_issues(item.spoken_tones, data["syllables"]):
            return Reference(path, speakers[key]["model"].split("-")[0] + " · synthetic", data, {})
    raise RuntimeError(f"No checked example for {item.id}")


async def _select(item: DrillItem, voice: str) -> Reference:
    if item.category not in DRILL_CATEGORIES:
        return await _online(item, voice)
    for candidate in (voice, BACKUPS[voice]):
        try:
            clip = await asyncio.wait_for(_online(item, candidate), timeout=3.5)
        except Exception as exc:
            logger.info("Reference unavailable for %s/%s: %s", item.id, candidate, exc)
            break
        if not clip.issues:
            return clip
    return await asyncio.to_thread(_studio, item, voice)


async def selected_reference(item: DrillItem, voice: str) -> Reference:
    voice = resolve_voice(voice)
    key = (item.id, voice)
    async with _lock(f"reference|{item.id}|{voice}"):
        if key not in _references:
            _references[key] = await _select(item, voice)
        return _references[key]


async def reference_analysis(item: DrillItem, voice: str) -> dict[str, Any]:
    clip = await selected_reference(item, voice)
    return {
        **clip.analysis,
        "speaker": clip.speaker,
        "contour_verified": not clip.issues,
        "contour_points": screened_points(clip.analysis, clip.issues),
    }


def clear_caches() -> None:
    _profiles.clear()
    _references.clear()
    _locks.clear()
