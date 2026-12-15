from __future__ import annotations

import asyncio
import hashlib
import io
import os
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf

TARGET_SR = 16000
VOICES = {
    "female": "zh-CN-XiaoxiaoNeural",
    "male": "zh-CN-YunxiNeural",
}
SYNTH_VOICES = {
    **VOICES,
    "xiaoyi": "zh-CN-XiaoyiNeural",
    "yunyang": "zh-CN-YunyangNeural",
}


def decode_audio_to_wav_bytes(
    raw_bytes: bytes, highpass_hz: int = 65, max_seconds: float | None = None
) -> tuple[np.ndarray, int]:
    limit = ["-t", f"{max_seconds:g}"] if max_seconds else []
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        "pipe:0",
        *limit,
        "-af",
        f"highpass=f={highpass_hz}",
        "-ac",
        "1",
        "-ar",
        str(TARGET_SR),
        "-f",
        "wav",
        "-acodec",
        "pcm_s16le",
        "pipe:1",
    ]
    try:
        proc = subprocess.run(
            cmd,
            input=raw_bytes,
            capture_output=True,
            check=True,
            timeout=15,
        )
        samples, sr = sf.read(io.BytesIO(proc.stdout), dtype="float32")
        if samples.ndim > 1:
            samples = np.mean(samples, axis=1)
        return samples.astype(np.float32), int(sr)
    except Exception:
        with sf.SoundFile(io.BytesIO(raw_bytes)) as handle:
            frames = int(max_seconds * handle.samplerate) if max_seconds else -1
            samples = handle.read(frames, dtype="float32")
            sr = handle.samplerate
        if samples.ndim > 1:
            samples = np.mean(samples, axis=1)
        return samples.astype(np.float32), int(sr)


def load_wav_file(path: Path) -> tuple[np.ndarray, int]:
    samples, sr = sf.read(str(path), dtype="float32")
    if samples.ndim > 1:
        samples = np.mean(samples, axis=1)
    return samples.astype(np.float32), int(sr)


def save_wav_file(path: Path, samples: np.ndarray, sr: int = TARGET_SR) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), samples, sr, subtype="PCM_16")


async def generate_reference_tts(
    text: str,
    cache_dir: Path,
    voice_key: str = "female",
    rate: str = "-12%",
) -> Path:
    import edge_tts

    voice = SYNTH_VOICES.get(voice_key, VOICES["female"])
    digest = hashlib.sha1(f"{text}|{voice}|{rate}".encode()).hexdigest()[:16]
    wav_path = cache_dir / f"{digest}_{voice_key}.wav"
    if wav_path.exists() and wav_path.stat().st_size > 1000:
        return wav_path

    cache_dir.mkdir(parents=True, exist_ok=True)
    mp3_bytes = bytearray()
    communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    async for chunk in communicate.stream():
        if chunk["type"] == "audio" and "data" in chunk:
            mp3_bytes.extend(chunk["data"])

    if not mp3_bytes:
        raise RuntimeError(f"edge-tts returned empty audio for {text!r}")

    samples, sr = decode_audio_to_wav_bytes(bytes(mp3_bytes), highpass_hz=60)
    tmp_path = wav_path.with_name(f"{wav_path.stem}.{os.getpid()}.tmp.wav")
    save_wav_file(tmp_path, samples, sr)
    os.replace(tmp_path, wav_path)
    return wav_path


def generate_reference_tts_sync(
    text: str,
    cache_dir: Path,
    voice_key: str = "female",
    rate: str = "-12%",
) -> Path:
    return asyncio.run(generate_reference_tts(text, cache_dir, voice_key=voice_key, rate=rate))
