from __future__ import annotations

import hashlib
import logging
import pickle
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import audio_io, phonemes
from .curriculum import DrillItem, build_item
from .phonemes import Recognition
from .pitch import PitchTrack, VoiceProfile, calibrate_voice_from_audio, extract_pitch_track

log = logging.getLogger("tone_coach")

ROOT_DIR = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT_DIR / ".cache" / "aishell3"
CONTENT_FILES: tuple[str, ...] = ("train/content.txt", "test/content.txt")
SPEAKER_FILE = "spk-info.txt"
MIN_SYLLABLES = 5
MAX_SYLLABLES = 24
CALIBRATION_CLIPS = 6
CALIBRATION_GAP_S = 0.25
EXTRACT_VERSION = 2
PHONE_BAND_HZ: tuple[float, float] = (300.0, 3400.0)
TEMPO_RANGE: tuple[float, float] = (0.85, 1.15)
SNR_DB_RANGE: tuple[float, float] = (8.0, 25.0)
RT60_RANGE: tuple[float, float] = (0.2, 0.8)
DEGRADATIONS: tuple[str, ...] = ("noise", "reverb", "phone", "reverb+noise")

EVAL_SPEAKERS: dict[str, str] = {
    "SSB0570": "female",
    "SSB0578": "female",
    "SSB0778": "female",
    "SSB0794": "female",
    "SSB0993": "female",
    "SSB1091": "female",
    "SSB1204": "female",
    "SSB1759": "female",
    "SSB1806": "female",
    "SSB1810": "female",
    "SSB1956": "female",
    "SSB1575": "female",
    "SSB1585": "female",
    "SSB1593": "female",
    "SSB1625": "female",
    "SSB0073": "male",
    "SSB0394": "male",
    "SSB0407": "male",
    "SSB0434": "male",
    "SSB0817": "male",
    "SSB0887": "male",
    "SSB1328": "male",
    "SSB1408": "male",
    "SSB1448": "male",
    "SSB1684": "male",
    "SSB1935": "male",
    "SSB0736": "male",
    "SSB1020": "male",
    "SSB1136": "male",
    "SSB1624": "male",
}


@dataclass(frozen=True)
class Utterance:
    speaker: str
    utt_id: str
    wav: str
    hanzi: str
    pinyin: str

    @property
    def tones(self) -> list[int]:
        return [int(p[-1]) for p in self.pinyin.split()]


@dataclass(frozen=True)
class ExtractConfig:
    train_per_speaker: int = 1000
    eval_per_speaker: int = 120
    augment_fraction: float = 1.0
    seed: int = 93

    @property
    def tag(self) -> str:
        return f"v{EXTRACT_VERSION}_t{self.train_per_speaker}_e{self.eval_per_speaker}_a{round(self.augment_fraction * 100)}_s{self.seed}"


@dataclass
class RealClip:
    speaker: str
    utt_id: str
    kind: str
    track: PitchTrack
    profile: VoiceProfile
    recognition: Recognition | None

    @property
    def clean(self) -> bool:
        return self.kind == "clean"


def parse_content_line(line: str, split: str) -> Utterance | None:
    name, _, body = line.strip().partition("\t")
    tokens = body.split()
    if not name.endswith(".wav") or len(tokens) < 2 or len(tokens) % 2:
        return None
    chars, pinyin = tokens[0::2], tokens[1::2]
    if not all(len(c) == 1 and "一" <= c <= "鿿" for c in chars):
        return None
    if not all(p[:-1].isalpha() and p[:-1].isascii() and p[-1] in "12345" for p in pinyin):
        return None
    utt_id = name[: -len(".wav")]
    speaker = utt_id[:7]
    return Utterance(speaker, utt_id, f"{split}/wav/{speaker}/{name}", "".join(chars), " ".join(pinyin))


def read_speakers(root: Path) -> dict[str, str]:
    genders: dict[str, str] = {}
    for line in (root / SPEAKER_FILE).read_text(encoding="utf-8").splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[0].startswith("SSB"):
            genders[parts[0].strip()] = parts[2].strip()
    return genders


def read_utterances(root: Path) -> list[Utterance]:
    out: list[Utterance] = []
    for rel in CONTENT_FILES:
        split = rel.split("/")[0]
        for line in (root / rel).read_text(encoding="utf-8").splitlines():
            utt = parse_content_line(line, split)
            if utt is not None:
                out.append(utt)
    return sorted(out, key=lambda u: u.utt_id)


def surface_item(utt: Utterance) -> DrillItem | None:
    if not MIN_SYLLABLES <= len(utt.hanzi) <= MAX_SYLLABLES:
        return None
    item = build_item(f"a3-{utt.utt_id}", "aishell3", utt.hanzi, utt.pinyin, "")
    if [s.hanzi for s in item.syllables] != list(utt.hanzi) or item.spoken_tones != utt.tones:
        return None
    return item


def training_speakers(genders: dict[str, str]) -> list[str]:
    return sorted(s for s in genders if s not in EVAL_SPEAKERS)


def clip_rng(*parts: object) -> np.random.Generator:
    digest = hashlib.sha256("|".join(str(p) for p in parts).encode()).digest()
    return np.random.default_rng(int.from_bytes(digest[:8], "little"))


@dataclass(frozen=True)
class ClipJob:
    utt: Utterance
    kind: str
    seed: int


def plan_speaker(speaker: str, utts: Sequence[Utterance], config: ExtractConfig) -> list[ClipJob]:
    usable = [u for u in utts if surface_item(u) is not None]
    held_out = speaker in EVAL_SPEAKERS
    count = config.eval_per_speaker if held_out else config.train_per_speaker
    rng = clip_rng("plan", speaker, config.seed)
    chosen = sorted(rng.choice(len(usable), min(count, len(usable)), replace=False).tolist()) if usable else []
    jobs: list[ClipJob] = []
    for i in chosen:
        utt = usable[i]
        jobs.append(ClipJob(utt, "clean", 0))
        if held_out or rng.random() < config.augment_fraction:
            seed = int(rng.integers(0, 2**31 - 1))
            jobs.append(ClipJob(utt, augment_recipe(clip_rng("recipe", utt.utt_id, seed)), seed))
    return jobs


def augment_recipe(rng: np.random.Generator) -> str:
    base = DEGRADATIONS[int(rng.integers(0, len(DEGRADATIONS)))]
    return f"tempo+{base}" if rng.random() < 0.5 else base


def _active_rms(x: np.ndarray, sr: int) -> float:
    frame = max(1, int(0.02 * sr))
    usable = len(x) // frame * frame
    if usable == 0:
        return float(np.sqrt(np.mean(x**2)) + 1e-9)
    rms = np.sqrt(np.mean(x[:usable].reshape(-1, frame) ** 2, axis=1))
    return float(np.mean(np.sort(rms)[len(rms) // 2 :]) + 1e-9)


def add_noise(x: np.ndarray, sr: int, rng: np.random.Generator, snr_db: float | None = None) -> np.ndarray:
    snr = float(rng.uniform(*SNR_DB_RANGE)) if snr_db is None else snr_db
    alpha = float(rng.uniform(0.0, 1.6))
    spec = np.fft.rfft(rng.normal(0.0, 1.0, len(x)))
    freqs = np.fft.rfftfreq(len(x), 1.0 / sr)
    spec *= 1.0 / np.maximum(freqs, 20.0) ** (alpha / 2.0)
    noise = np.fft.irfft(spec, len(x))
    noise *= _active_rms(x, sr) / (float(np.sqrt(np.mean(noise**2))) + 1e-12) / (10.0 ** (snr / 20.0))
    return x + noise


def add_reverb(x: np.ndarray, sr: int, rng: np.random.Generator, rt60: float | None = None) -> np.ndarray:
    from scipy.signal import fftconvolve

    t60 = float(rng.uniform(*RT60_RANGE)) if rt60 is None else rt60
    n = int(t60 * 1.2 * sr)
    t = np.arange(n) / sr
    rir = rng.normal(0.0, 1.0, n) * np.exp(-6.9 * t / t60)
    rir[: int(0.002 * sr)] = 0.0
    rir *= float(rng.uniform(0.3, 0.8)) / (float(np.sqrt(np.sum(rir**2))) + 1e-12)
    rir[0] = 1.0
    return fftconvolve(x, rir)[: len(x)]


def phone_band(x: np.ndarray, sr: int) -> np.ndarray:
    from scipy.signal import butter, resample_poly, sosfilt

    low, high = PHONE_BAND_HZ
    y = np.asarray(sosfilt(butter(2, low, btype="highpass", fs=sr, output="sos"), x), dtype=np.float64)
    y = np.asarray(sosfilt(butter(10, high, btype="lowpass", fs=sr, output="sos"), y), dtype=np.float64)
    if sr % 8000 == 0:
        y = np.asarray(resample_poly(resample_poly(y, 1, sr // 8000), sr // 8000, 1), dtype=np.float64)[: len(x)]
    return y


TEMPO_FRAME_S = 0.04
TEMPO_SEARCH_S = 0.012


def change_tempo(x: np.ndarray, sr: int, factor: float) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    n = max(4, int(round(TEMPO_FRAME_S * sr)) // 2 * 2)
    hop = n // 2
    tol = int(round(TEMPO_SEARCH_S * sr))
    out_len = int(round(len(x) / factor))
    frames = out_len // hop + 2
    pad = np.concatenate([np.zeros(tol), x, np.zeros(int(frames * hop * factor) + n + 2 * tol + hop)])
    window = 0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(n) / n)
    y = np.zeros(frames * hop + n)
    prev = tol
    for k in range(frames):
        target = int(round(k * hop * factor)) + tol
        best = target
        if k > 0:
            ref = pad[prev + hop : prev + hop + n]
            corr = np.correlate(pad[target - tol : target + tol + n], ref, mode="valid")
            best = target - tol + int(np.argmax(corr))
        y[k * hop : k * hop + n] += pad[best : best + n] * window
        prev = best
    return y[:out_len]


def augment(x: np.ndarray, sr: int, kind: str, seed: int) -> np.ndarray:
    rng = clip_rng("augment", kind, seed)
    y = np.asarray(x, dtype=np.float64)
    for step in kind.split("+"):
        if step == "tempo":
            y = change_tempo(y, sr, float(rng.uniform(*TEMPO_RANGE)))
        elif step == "noise":
            y = add_noise(y, sr, rng)
        elif step == "reverb":
            y = add_reverb(y, sr, rng)
        elif step == "phone":
            y = phone_band(y, sr)
        elif step != "clean":
            raise ValueError(f"unknown augmentation step {step!r}: use clean, tempo, {', '.join(DEGRADATIONS)}")
    peak = float(np.max(np.abs(y))) if len(y) else 0.0
    if peak > 0.99:
        y *= 0.99 / peak
    return (np.round(y * 32767.0) / 32767.0).astype(np.float32)


RUNTIME_HIGHPASS_HZ = 65.0


def decode_runtime_like(samples: np.ndarray, sr: int) -> tuple[np.ndarray, int]:
    from math import gcd

    from scipy.signal import butter, resample_poly, sosfilt

    x = np.asarray(samples, dtype=np.float64)
    if x.ndim > 1:
        x = x.mean(axis=1)
    x = np.asarray(sosfilt(butter(2, RUNTIME_HIGHPASS_HZ, btype="highpass", fs=sr, output="sos"), x), dtype=np.float64)
    if sr != audio_io.TARGET_SR:
        g = gcd(int(sr), audio_io.TARGET_SR)
        x = np.asarray(resample_poly(x, audio_io.TARGET_SR // g, int(sr) // g), dtype=np.float64)
    x = np.clip(np.round(x * 32767.0), -32768, 32767) / 32768.0
    return x.astype(np.float32), audio_io.TARGET_SR


def decode_clip(root: Path, utt: Utterance) -> tuple[np.ndarray, int]:
    samples, sr = audio_io.load_wav_file(root / utt.wav)
    return decode_runtime_like(samples, sr)


def speaker_profile(root: Path, utts: Sequence[Utterance]) -> VoiceProfile:
    parts: list[np.ndarray] = []
    sr = audio_io.TARGET_SR
    for utt in sorted(utts, key=lambda u: u.utt_id)[:CALIBRATION_CLIPS]:
        samples, sr = decode_clip(root, utt)
        parts += [samples, np.zeros(int(CALIBRATION_GAP_S * sr), dtype=np.float32)]
    return calibrate_voice_from_audio(np.concatenate(parts), sr)


def compact(track: PitchTrack) -> PitchTrack:
    return PitchTrack(
        times=track.times.astype(np.float32),
        f0_hz=track.f0_hz.astype(np.float32),
        semitones=track.semitones.astype(np.float32),
        intensity_db=track.intensity_db.astype(np.float32),
        voiced=track.voiced,
        duration=track.duration,
        time_step=track.time_step,
    )


def expand(track: PitchTrack) -> PitchTrack:
    return PitchTrack(
        times=track.times.astype(np.float64),
        f0_hz=track.f0_hz.astype(np.float64),
        semitones=track.semitones.astype(np.float64),
        intensity_db=track.intensity_db.astype(np.float64),
        voiced=track.voiced,
        duration=track.duration,
        time_step=track.time_step,
    )


def extract_speaker(root: Path, speaker: str, jobs: Sequence[ClipJob], calibration: Sequence[Utterance]) -> list[RealClip]:
    profile = speaker_profile(root, calibration)
    clips: list[RealClip] = []
    for job in jobs:
        samples, sr = decode_clip(root, job.utt)
        if job.kind != "clean":
            samples = augment(samples, sr, job.kind, job.seed)
        track = extract_pitch_track(samples, sr, profile)
        recognition = phonemes.recognize(samples, sr)
        clips.append(RealClip(speaker, job.utt.utt_id, job.kind, compact(track), profile, recognition))
    return clips


def cache_path(config: ExtractConfig, speaker: str) -> Path:
    return CACHE_DIR / config.tag / f"{speaker}.pkl"


def save_clips(path: Path, clips: list[RealClip]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("wb") as fh:
        pickle.dump(clips, fh, protocol=pickle.HIGHEST_PROTOCOL)
    tmp.replace(path)


def load_clips(config: ExtractConfig, speakers: Sequence[str], allow_eval: bool = False) -> list[RealClip]:
    forbidden = sorted(set(speakers) & set(EVAL_SPEAKERS))
    if forbidden and not allow_eval:
        raise ValueError(f"held-out AISHELL-3 eval speakers cannot be used for training: {forbidden}")
    clips: list[RealClip] = []
    missing: list[str] = []
    for speaker in speakers:
        path = cache_path(config, speaker)
        if not path.is_file():
            missing.append(speaker)
            continue
        with path.open("rb") as fh:
            clips.extend(pickle.load(fh))
    if missing:
        log.warning("no cached AISHELL-3 features for %d speakers (run scripts/extract_aishell3.py)", len(missing))
    return clips


def items_by_utt(utts: Sequence[Utterance]) -> dict[str, DrillItem]:
    out: dict[str, DrillItem] = {}
    for utt in utts:
        item = surface_item(utt)
        if item is not None:
            out[utt.utt_id] = item
    return out


def label_findings(utts: Sequence[Utterance]) -> dict[str, int]:
    found = {
        "utterances": len(utts),
        "syllables": 0,
        "neutral": 0,
        "t3_t3_pairs": 0,
        "t2_t3_pairs": 0,
        "yi_t2_before_t4": 0,
        "yi_t1_before_t4": 0,
        "yi_t4_before_t123": 0,
        "yi_t1_before_t123": 0,
        "bu_t2_before_t4": 0,
        "bu_t4_before_t4": 0,
        "sandhi_fixed_point": 0,
        "usable": 0,
    }
    for utt in utts:
        tones = utt.tones
        found["syllables"] += len(tones)
        found["neutral"] += tones.count(5)
        for i in range(len(tones) - 1):
            a, b, ch = tones[i], tones[i + 1], utt.hanzi[i]
            found["t3_t3_pairs"] += a == 3 and b == 3
            found["t2_t3_pairs"] += a == 2 and b == 3
            if ch == "一":
                found["yi_t2_before_t4"] += a == 2 and b == 4
                found["yi_t1_before_t4"] += a == 1 and b == 4
                found["yi_t4_before_t123"] += a == 4 and b in (1, 2, 3)
                found["yi_t1_before_t123"] += a == 1 and b in (1, 2, 3)
            if ch == "不":
                found["bu_t2_before_t4"] += a == 2 and b == 4
                found["bu_t4_before_t4"] += a == 4 and b == 4
        item = build_item("probe", "aishell3", utt.hanzi, utt.pinyin, "")
        found["sandhi_fixed_point"] += item.spoken_tones == tones
        found["usable"] += surface_item(utt) is not None
    return found
