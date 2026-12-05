from __future__ import annotations

import hashlib
import logging
import pickle
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .benchmark import DEFAULT_PITCH, DEFAULT_RATE, EVAL_VOICES, TrackCache
from .connected_train import TRAINING_VOICES, real_segments
from .curriculum import DrillItem, build_item
from .pitch import PitchTrack, VoiceProfile, extract_pitch_track
from .real_corpus import (
    EVAL_SPEAKERS,
    RealClip,
    Utterance,
    augment,
    augment_recipe,
    clip_rng,
    compact,
    decode_clip,
)
from .segmenter import SyllableSegment
from .short_words import SHORT_WORDS

log = logging.getLogger("tone_coach")

ROOT_DIR = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT_DIR / ".cache" / "windows"
WINDOW_VERSION = 3
SHORT_LENGTHS: tuple[int, ...] = (1, 2, 3, 4)
PAD_RANGE_S: tuple[float, float] = (0.15, 0.45)
FADE_S = 0.015
TAIL_S = 0.03
EDGE_S = 0.3
NOISE_GUARD_S = 0.08
MIN_NOISE_S = 0.05
FALLBACK_NOISE_RMS = 1e-4
CUT_GAP_S = 0.2


@dataclass(frozen=True)
class WindowConfig:
    per_length: int = 1
    eval_per_length: int = 2
    degrade_fraction: float = 0.5
    seed: int = 41

    @property
    def tag(self) -> str:
        return f"w{WINDOW_VERSION}_p{self.per_length}_e{self.eval_per_length}_d{round(self.degrade_fraction * 100)}_s{self.seed}"


@dataclass
class WindowClip:
    speaker: str
    utt_id: str
    start: int
    hanzi: str
    pinyin: str
    kind: str
    track: PitchTrack
    profile: VoiceProfile
    truth: tuple[tuple[float, float], ...] = ()
    gaps: tuple[float, float] = (float("inf"), float("inf"))

    @property
    def cut_flags(self) -> tuple[float, float]:
        return (float(self.gaps[0] < CUT_GAP_S), float(self.gaps[1] < CUT_GAP_S))

    @property
    def tones(self) -> list[int]:
        return [int(p[-1]) for p in self.pinyin.split()]

    @property
    def clean(self) -> bool:
        return self.kind == "clean"

    @property
    def key(self) -> str:
        return f"{self.utt_id}:{self.start}:{len(self.hanzi)}"


def plan_windows(n_syllables: int, per_length: int, rng: np.random.Generator) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for length in SHORT_LENGTHS:
        choices = n_syllables - length + 1
        if choices <= 0:
            continue
        starts = rng.choice(choices, size=min(per_length, choices), replace=False)
        out += [(int(s), length) for s in sorted(starts.tolist())]
    return out


def window_bounds(segments: Sequence[SyllableSegment], start: int, length: int) -> tuple[float, float]:
    first, last = segments[start], segments[start + length - 1]
    left = segments[start - 1].end_s if start > 0 else max(0.0, first.start_s - EDGE_S)
    if start + length < len(segments):
        gap = max(0.0, segments[start + length].start_s - last.end_s)
        right = last.end_s + min(TAIL_S, 0.3 * gap)
    else:
        right = last.end_s + EDGE_S
    return left, right


def edge_gaps(segments: Sequence[SyllableSegment], start: int, length: int) -> tuple[float, float]:
    end = start + length
    left = segments[start].start_s - segments[start - 1].end_s if start > 0 else float("inf")
    right = segments[end].start_s - segments[end - 1].end_s if end < len(segments) else float("inf")
    return max(0.0, left), max(0.0, right)


def background_noise(samples: np.ndarray, sr: int, segments: Sequence[SyllableSegment]) -> np.ndarray:
    head = samples[: max(0, int((segments[0].start_s - NOISE_GUARD_S) * sr))]
    tail = samples[min(len(samples), int((segments[-1].end_s + 2 * NOISE_GUARD_S) * sr)) :]
    noise = head if len(head) >= len(tail) else tail
    return np.asarray(noise, dtype=np.float64)


def _pad(noise: np.ndarray, n: int, sr: int, rng: np.random.Generator) -> np.ndarray:
    if len(noise) < int(MIN_NOISE_S * sr):
        return rng.normal(0.0, FALLBACK_NOISE_RMS, n)
    reps = n // len(noise) + 2
    tiled = np.concatenate([noise if k % 2 == 0 else noise[::-1] for k in range(reps)])
    offset = int(rng.integers(0, len(noise)))
    return tiled[offset : offset + n]


def cut_window(
    samples: np.ndarray, sr: int, left_s: float, right_s: float, noise: np.ndarray, rng: np.random.Generator
) -> tuple[np.ndarray, float]:
    a = max(0, int(round(left_s * sr)))
    b = min(len(samples), max(a + 1, int(round(right_s * sr))))
    core = np.asarray(samples[a:b], dtype=np.float64).copy()
    fade = min(len(core) // 4, int(FADE_S * sr))
    if fade > 0:
        ramp = np.linspace(0.0, 1.0, fade)
        core[:fade] *= ramp
        core[-fade:] *= ramp[::-1]
    pre = _pad(noise, int(rng.uniform(*PAD_RANGE_S) * sr), sr, rng)
    post = _pad(noise, int(rng.uniform(*PAD_RANGE_S) * sr), sr, rng)
    return np.concatenate([pre, core, post]).astype(np.float32), (len(pre) - a) / sr


def window_item(clip: WindowClip) -> DrillItem | None:
    item = build_item(f"w-{clip.key}", "window", clip.hanzi, clip.pinyin, "")
    if [s.hanzi for s in item.syllables] != list(clip.hanzi) or item.spoken_tones != clip.tones:
        return None
    return item


def extract_speaker_windows(
    root: Path,
    speaker: str,
    clips: Sequence[RealClip],
    utts: dict[str, Utterance],
    items: dict[str, DrillItem],
    config: WindowConfig,
) -> list[WindowClip]:
    held_out = speaker in EVAL_SPEAKERS
    per_length = config.eval_per_length if held_out else config.per_length
    out: list[WindowClip] = []
    for clip in sorted((c for c in clips if c.clean), key=lambda c: c.utt_id):
        item = items.get(clip.utt_id)
        utt = utts.get(clip.utt_id)
        found = real_segments(clip, item) if item is not None else None
        if item is None or utt is None or found is None:
            continue
        _, segments = found
        samples, sr = decode_clip(root, utt)
        noise = background_noise(samples, sr, segments)
        rng = clip_rng("windows", clip.utt_id, config.seed)
        bases = [s.pinyin_base for s in item.syllables]
        tones = item.spoken_tones
        for start, length in plan_windows(len(segments), per_length, rng):
            left, right = window_bounds(segments, start, length)
            audio, shift = cut_window(samples, sr, left, right, noise, rng)
            truth = tuple((seg.start_s + shift, seg.end_s + shift) for seg in segments[start : start + length])
            gaps = edge_gaps(segments, start, length)
            kinds = ["clean"]
            if held_out or rng.random() < config.degrade_fraction:
                kinds.append(augment_recipe(rng))
            window_pinyin = " ".join(
                f"{b}{t}" for b, t in zip(bases[start : start + length], tones[start : start + length], strict=True)
            )
            for kind in kinds:
                seed = int(rng.integers(0, 2**31 - 1))
                x = audio if kind == "clean" else augment(audio, sr, kind, seed)
                track = extract_pitch_track(x, sr, clip.profile)
                out.append(
                    WindowClip(
                        speaker=speaker,
                        utt_id=clip.utt_id,
                        start=start,
                        hanzi=item.hanzi[start : start + length],
                        pinyin=window_pinyin,
                        kind=kind,
                        track=compact(track),
                        profile=clip.profile,
                        truth=truth if "tempo" not in kind else (),
                        gaps=gaps,
                    )
                )
    return out


def cache_path(config: WindowConfig, speaker: str) -> Path:
    return CACHE_DIR / config.tag / f"{speaker}.pkl"


def save_windows(path: Path, windows: list[WindowClip]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("wb") as fh:
        pickle.dump(windows, fh, protocol=pickle.HIGHEST_PROTOCOL)
    tmp.replace(path)


def load_windows(config: WindowConfig, speakers: Sequence[str], allow_eval: bool = False) -> list[WindowClip]:
    forbidden = sorted(set(speakers) & set(EVAL_SPEAKERS))
    if forbidden and not allow_eval:
        raise ValueError(f"held-out AISHELL-3 eval speakers cannot be used for training: {forbidden}")
    out: list[WindowClip] = []
    missing = 0
    for speaker in speakers:
        path = cache_path(config, speaker)
        if not path.is_file():
            missing += 1
            continue
        with path.open("rb") as fh:
            out.extend(pickle.load(fh))
    if missing:
        log.warning("no cached AISHELL-3 windows for %d speakers (run scripts/extract_windows.py)", missing)
    return out


WORD_CACHE_DIR = ROOT_DIR / ".cache" / "short_tts"
WORD_VOICES: tuple[str, ...] = TRAINING_VOICES
TAIWAN_VOICES: frozenset[str] = frozenset({"hsiaochen", "hsiaoyu", "yunjhe"})
WORD_VARIANTS: tuple[tuple[str, str], ...] = (
    (DEFAULT_RATE, DEFAULT_PITCH),
    ("-25%", DEFAULT_PITCH),
    (DEFAULT_RATE, "-20Hz"),
)


@dataclass
class WordRecord:
    word: int
    voice: str
    rate: str
    pitch: str
    track: PitchTrack
    profile: VoiceProfile


def word_items() -> list[DrillItem]:
    return [build_item(f"word-{i}", "word", hanzi, pinyin, "") for i, (hanzi, pinyin) in enumerate(SHORT_WORDS)]


def voice_words(voice: str, items: Sequence[DrillItem]) -> list[int]:
    if voice in TAIWAN_VOICES:
        return [i for i, item in enumerate(items) if 5 not in item.spoken_tones]
    return list(range(len(items)))


def _word_cache_path(voice: str, rate: str, pitch: str) -> Path:
    digest = hashlib.sha1(repr(SHORT_WORDS).encode()).hexdigest()[:10]
    return WORD_CACHE_DIR / f"words_{voice}_{rate}_{pitch}_{digest}.pkl".replace("%", "p").replace("+", "plus")


async def load_word_records(voices: Sequence[str] = WORD_VOICES, cache: TrackCache | None = None) -> list[WordRecord]:
    forbidden = set(voices) & set(EVAL_VOICES)
    if forbidden:
        raise ValueError(f"eval voices cannot be used for training: {sorted(forbidden)}")
    cache = cache or TrackCache()
    items = word_items()
    WORD_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    records: list[WordRecord] = []
    for voice in voices:
        indices = voice_words(voice, items)
        for rate, pitch in WORD_VARIANTS:
            path = _word_cache_path(voice, rate, pitch)
            if path.exists():
                with path.open("rb") as fh:
                    records.extend(pickle.load(fh))
                continue
            await cache.prefetch((items[i].hanzi, voice, rate, pitch) for i in indices)
            profile = await cache.profile(voice)
            batch: list[WordRecord] = []
            for i in indices:
                key = (items[i].hanzi, voice, rate, pitch)
                track = await cache.track(*key)
                batch.append(WordRecord(i, voice, rate, pitch, compact(track), profile))
                for store in (cache.clips, cache.tracks):
                    store.pop(key, None)
            tmp = path.with_suffix(".tmp")
            with tmp.open("wb") as fh:
                pickle.dump(batch, fh)
            tmp.replace(path)
            log.info("cached %s %s %s: %d words", voice, rate, pitch, len(batch))
            records.extend(batch)
    return records



SYNTH_SR = 16000
SYNTH_LENGTH_P: tuple[float, ...] = (0.3, 0.35, 0.2, 0.15)
SYNTH_TONE_P: tuple[float, ...] = (0.21, 0.21, 0.21, 0.21, 0.16)
SYNTH_PROFILE_RATE = 0.7


@dataclass
class SynthClip:
    index: int
    tones: tuple[int, ...]
    track: PitchTrack
    profile: VoiceProfile | None


def synth_tone_sequence(rng: np.random.Generator) -> list[int]:
    count = int(rng.choice(SHORT_LENGTHS, p=SYNTH_LENGTH_P))
    tones = [int(rng.integers(1, 5))]
    for _ in range(count - 1):
        tone = int(rng.choice(5, p=SYNTH_TONE_P)) + 1
        if tone == 3 and tones[-1] == 3:
            tones[-1] = 2
        tones.append(tone)
    return tones


def textbook_knots(tone: int, prev: int | None, final: bool, rng: np.random.Generator) -> tuple[list[float], list[float]]:
    u = rng.uniform
    if tone == 1:
        level = u(4.1, 5.0)
        return [0.0, 1.0], [level + u(-0.2, 0.2), level + u(-0.35, 0.1)]
    if tone == 2:
        start = u(2.2, 3.4)
        return [0.0, u(0.2, 0.45), 1.0], [start, start - u(0.0, 0.4), u(4.0, 5.1)]
    if tone == 3:
        start, low = u(1.8, 3.0), u(0.5, 1.5)
        if final:
            return [0.0, u(0.35, 0.65), 1.0], [start, low, u(1.8, 3.8)]
        return [0.0, u(0.6, 0.9), 1.0], [start, low, low + u(0.0, 0.4)]
    if tone == 4:
        top = u(4.2, 5.2)
        return [0.0, u(0.05, 0.2), 1.0], [top - u(0.0, 0.3), top, u(0.8, 2.0) if final else u(1.6, 3.0)]
    base = {1: u(2.0, 3.0), 2: u(2.4, 3.3), 3: u(3.0, 4.0), 4: u(1.0, 2.0)}.get(prev or 0, u(1.5, 2.5))
    return [0.0, 1.0], [base, base - u(0.0, 0.6)]


def textbook_audio(tones: Sequence[int], rng: np.random.Generator) -> tuple[np.ndarray, float, float]:
    u = rng.uniform
    sr = SYNTH_SR
    low_hz = u(75.0, 230.0)
    span_st = u(8.0, 15.0)
    unit = u(0.17, 0.33)
    times: list[float] = []
    chao: list[float] = []
    spans: list[tuple[float, float, float]] = []
    clock = u(*PAD_RANGE_S)
    for i, tone in enumerate(tones):
        final = i == len(tones) - 1
        dur = unit * u(0.85, 1.15) * (u(1.0, 1.35) if final else 1.0) * (u(0.4, 0.7) if tone == 5 else 1.0)
        pos, val = textbook_knots(tone, tones[i - 1] if i else None, final, rng)
        inner = (clock + min(0.03, 0.15 * dur), clock + dur - min(0.02, 0.1 * dur))
        times += [inner[0] + p * (inner[1] - inner[0]) for p in pos]
        chao += val
        spans.append((clock, clock + dur, u(0.3, 0.6) if tone == 5 else u(0.6, 1.0)))
        clock += dur + (0.0 if rng.random() < 0.5 else u(0.02, 0.12))
    total = clock + u(*PAD_RANGE_S)
    t = np.arange(int(total * sr)) / sr
    curve = np.interp(t, times, chao) - u(0.0, 0.6) * (t - spans[0][0])
    wobble = np.cumsum(rng.normal(0.0, 1.0, len(t) // 160 + 2))
    wobble = 0.15 * (wobble - wobble.mean()) / (wobble.std() + 1e-9)
    curve = curve + np.interp(t, np.arange(len(wobble)) * 0.01, wobble)
    f0 = low_hz * 2.0 ** ((curve - 1.0) / 4.0 * span_st / 12.0)
    phase = 2.0 * np.pi * np.cumsum(f0) / sr
    tilt = u(0.8, 1.5)
    wave = np.asarray(sum(np.sin(k * phase) / k**tilt for k in range(1, int(rng.integers(8, 17)))))
    env = np.zeros(len(t))
    for start, end, gain in spans:
        a, b = int(start * sr), min(len(t), int(end * sr))
        ramp = max(1, min((b - a) // 3, int(u(0.015, 0.04) * sr)))
        piece = np.full(b - a, gain)
        piece[:ramp] *= np.linspace(0.0, 1.0, ramp)
        piece[-ramp:] *= np.linspace(1.0, 0.0, ramp)
        env[a:b] = np.maximum(env[a:b], piece)
    x = wave * env
    for start, _, _ in spans:
        if rng.random() < 0.4:
            a = int(start * sr)
            lo = max(0, a - int(u(0.04, 0.1) * sr))
            x[lo:a] += np.diff(rng.normal(0.0, u(0.03, 0.15), a - lo + 1))
    x = x / (np.max(np.abs(x)) + 1e-9) * 0.5
    x = x + rng.normal(0.0, 0.5 * 10 ** (-u(25.0, 45.0) / 20.0), len(x))
    return x.astype(np.float32), low_hz, low_hz * 2.0 ** (span_st / 12.0)


def synth_clip(index: int, seed: int) -> SynthClip:
    rng = np.random.default_rng([seed, index])
    tones = synth_tone_sequence(rng)
    audio, low_hz, high_hz = textbook_audio(tones, rng)
    profile = None
    if rng.random() < SYNTH_PROFILE_RATE:
        lo = low_hz * 2.0 ** (rng.normal(0.0, 1.0) / 12.0)
        hi = high_hz * 2.0 ** (rng.normal(0.0, 1.0) / 12.0)
        profile = VoiceProfile(f0_low_hz=lo, f0_high_hz=hi, f0_median_hz=float(np.sqrt(lo * hi)), calibrated=True)
    track = extract_pitch_track(audio, SYNTH_SR, profile)
    return SynthClip(index, tuple(tones), compact(track), profile)
