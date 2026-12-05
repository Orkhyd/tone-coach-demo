from __future__ import annotations

import dataclasses
import hashlib
import logging
import pickle
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np

from . import phonemes
from .benchmark import (
    DEFAULT_PITCH,
    DEFAULT_RATE,
    EVAL_VOICES,
    TRAIN_VOICES,
    TrackCache,
)
from .connected import FEATURE_VERSION, N_CLASSES, ConnectedModel, Mlp, context_features, softmax, utterance_features
from .connected_corpus import HANDWRITTEN_SENTENCES, TRAIN_SENTENCES
from .curriculum import DrillItem, build_item
from .pitch import PitchTrack, VoiceProfile
from .real_corpus import EVAL_SPEAKERS, RealClip, clip_rng, expand
from .segmenter import SyllableSegment, segment_anchored

log = logging.getLogger("tone_coach")

ROOT_DIR = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT_DIR / ".cache" / "connected"

__all__ = ["TRAIN_SENTENCES"]

TRAINING_VOICES: tuple[str, ...] = (*TRAIN_VOICES, "hsiaochen", "hsiaoyu", "xiaobei")
RANGE_FACTORS: tuple[float, ...] = (1.0, 0.75, 1.35)

AUGMENT_VARIANTS: tuple[tuple[str, str], ...] = (
    (DEFAULT_RATE, DEFAULT_PITCH),
    ("-25%", DEFAULT_PITCH),
    ("+0%", DEFAULT_PITCH),
    (DEFAULT_RATE, "-20Hz"),
    (DEFAULT_RATE, "+20Hz"),
)
BASE_VARIANT: tuple[str, str] = (DEFAULT_RATE, DEFAULT_PITCH)


def train_items() -> list[DrillItem]:
    return [build_item(f"train-{i}", "train", hanzi, pinyin, "") for i, (hanzi, pinyin) in enumerate(TRAIN_SENTENCES)]


@dataclass
class ClipRecord:
    sentence: int
    voice: str
    rate: str
    pitch: str
    track: PitchTrack
    profile: VoiceProfile
    anchors: list[float] | None


def _variants_for(voice: str, variants: Sequence[tuple[str, str]]) -> Sequence[tuple[str, str]]:
    return variants if voice in TRAIN_VOICES else (BASE_VARIANT,)


def _cache_path(voice: str, rate: str, pitch: str, chunk: str) -> Path:
    return CACHE_DIR / f"clips{chunk}_{voice}_{rate}_{pitch}.pkl".replace("%", "p").replace("+", "plus")


def _chunks() -> list[tuple[str, range]]:
    split = len(HANDWRITTEN_SENTENCES)
    return [("", range(0, split)), ("_g", range(split, len(TRAIN_SENTENCES)))]


async def load_records(
    voices: Sequence[str],
    variants: Sequence[tuple[str, str]] = AUGMENT_VARIANTS,
    cache: TrackCache | None = None,
) -> list[ClipRecord]:
    forbidden = set(voices) & set(EVAL_VOICES)
    if forbidden:
        raise ValueError(f"eval voices cannot be used for training: {sorted(forbidden)}")
    cache = cache or TrackCache()
    items = train_items()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    records: list[ClipRecord] = []
    for voice in voices:
        for rate, pitch in _variants_for(voice, variants):
            for chunk, indices in _chunks():
                path = _cache_path(voice, rate, pitch, chunk)
                if path.exists():
                    with path.open("rb") as fh:
                        records.extend(pickle.load(fh))
                    continue
                await cache.prefetch((items[i].hanzi, voice, rate, pitch) for i in indices)
                profile = await cache.profile(voice)
                batch: list[ClipRecord] = []
                for idx in indices:
                    item = items[idx]
                    track = await cache.track(item.hanzi, voice, rate, pitch)
                    recognition = await cache.recognition(item.hanzi, voice, rate, pitch)
                    anchors = phonemes.check_sounds(item, recognition).anchors if recognition is not None else None
                    batch.append(ClipRecord(idx, voice, rate, pitch, track, profile, anchors))
                    for store in (cache.clips, cache.tracks, cache.recognitions):
                        store.pop((item.hanzi, voice, rate, pitch), None)
                tmp = path.with_suffix(".tmp")
                with tmp.open("wb") as fh:
                    pickle.dump(batch, fh)
                tmp.replace(path)
                log.info("cached %s %s %s %s: %d clips", voice, rate, pitch, chunk or "hw", len(batch))
                records.extend(batch)
    return records


def record_segments(record: ClipRecord, item: DrillItem) -> list[SyllableSegment] | None:
    return segment_anchored(record.track, len(item.syllables), record.anchors)


@dataclass
class Corpus:
    x: np.ndarray
    y: np.ndarray
    voice: np.ndarray
    sentence: np.ndarray
    clip: np.ndarray
    base: np.ndarray
    fold: np.ndarray
    real: np.ndarray
    version: int = FEATURE_VERSION

    def subset(self, mask: np.ndarray) -> Corpus:
        return Corpus(
            self.x[mask],
            self.y[mask],
            self.voice[mask],
            self.sentence[mask],
            self.clip[mask],
            self.base[mask],
            self.fold[mask],
            self.real[mask],
        )


def merge_corpora(parts: Sequence[Corpus]) -> Corpus:
    offset = 0
    clips: list[np.ndarray] = []
    for part in parts:
        clips.append(part.clip + offset)
        offset += int(part.clip.max()) + 1 if len(part.clip) else 0
    return Corpus(
        x=np.concatenate([p.x for p in parts]),
        y=np.concatenate([p.y for p in parts]),
        voice=np.concatenate([p.voice for p in parts]),
        sentence=np.concatenate([p.sentence for p in parts]),
        clip=np.concatenate(clips),
        base=np.concatenate([p.base for p in parts]),
        fold=np.concatenate([p.fold for p in parts]),
        real=np.concatenate([p.real for p in parts]),
    )


def speaker_fold(speaker: str, folds: int = 3) -> int:
    return int(hashlib.sha256(speaker.encode()).hexdigest(), 16) % folds


@dataclass(frozen=True)
class Hyper:
    hidden: int = 128
    l2: float = 1e-3
    epochs: int = 30
    dropout: float = 0.3
    context_hidden: int = 64
    context_l2: float = 1e-3
    context_epochs: int = 30
    context_dropout: float = 0.3
    lr: float = 3e-3
    batch: int = 256
    neutral_weight: float = 1.0
    device: str = "cpu"


def scale_range(track: PitchTrack, factor: float) -> PitchTrack:
    if factor == 1.0:
        return track
    st = track.semitones
    center = float(np.nanmedian(st)) if np.any(~np.isnan(st)) else 0.0
    return dataclasses.replace(track, semitones=center + (st - center) * factor)


def build_corpus(records: Sequence[ClipRecord], factors: Sequence[float] = (1.0,)) -> Corpus:
    items = train_items()
    xs: list[np.ndarray] = []
    ys: list[int] = []
    voices: list[str] = []
    sentences: list[int] = []
    clips: list[int] = []
    base: list[bool] = []
    clip_id = 0
    for record in records:
        item = items[record.sentence]
        segments = record_segments(record, item)
        if segments is None:
            continue
        is_base = (record.rate, record.pitch) == BASE_VARIANT
        for copy, factor in enumerate(factors):
            profile = record.profile if copy == 0 or (clip_id + copy) % 2 else None
            xs.append(utterance_features(scale_range(record.track, factor), segments, profile))
            n = len(segments)
            ys.extend(item.spoken_tones)
            voices.extend([record.voice] * n)
            sentences.extend([record.sentence] * n)
            clips.extend([clip_id] * n)
            base.extend([is_base and factor == 1.0] * n)
            clip_id += 1
    sentence_arr = np.asarray(sentences)
    return Corpus(
        x=np.concatenate(xs, axis=0),
        y=np.asarray(ys, dtype=np.int64) - 1,
        voice=np.asarray(voices),
        sentence=sentence_arr,
        clip=np.asarray(clips),
        base=np.asarray(base, dtype=bool),
        fold=(sentence_arr // 3) % 3,
        real=np.zeros(len(ys), dtype=bool),
    )


REAL_PROFILE_RATE = 0.7


def real_segments(clip: RealClip, item: DrillItem) -> tuple[PitchTrack, list[SyllableSegment]] | None:
    anchors = phonemes.check_sounds(item, clip.recognition).anchors if clip.recognition is not None else None
    track = expand(clip.track)
    segments = segment_anchored(track, len(item.syllables), anchors)
    return (track, segments) if segments is not None else None


def build_real_corpus(clips: Sequence[RealClip], items: dict[str, DrillItem], seed: int = 0) -> Corpus:
    forbidden = sorted({c.speaker for c in clips} & set(EVAL_SPEAKERS))
    if forbidden:
        raise ValueError(f"held-out AISHELL-3 eval speakers cannot enter a training corpus: {forbidden}")
    xs: list[np.ndarray] = []
    ys: list[int] = []
    voices: list[str] = []
    sentences: list[int] = []
    clip_ids: list[int] = []
    base: list[bool] = []
    folds: list[int] = []
    for clip_id, clip in enumerate(clips):
        rng = clip_rng("corpus", clip.utt_id, clip.kind, seed)
        factor = float(rng.choice(RANGE_FACTORS))
        use_profile = bool(rng.random() < REAL_PROFILE_RATE)
        item = items.get(clip.utt_id)
        found = real_segments(clip, item) if item is not None else None
        if item is None or found is None:
            continue
        track, segments = found
        xs.append(utterance_features(scale_range(track, factor), segments, clip.profile if use_profile else None))
        n = len(segments)
        ys.extend(item.spoken_tones)
        voices.extend([clip.speaker] * n)
        sentences.extend([int(clip.utt_id[3:])] * n)
        clip_ids.extend([clip_id] * n)
        base.extend([clip.clean and factor == 1.0 and use_profile] * n)
        folds.extend([speaker_fold(clip.speaker)] * n)
    return Corpus(
        x=np.concatenate(xs, axis=0),
        y=np.asarray(ys, dtype=np.int64) - 1,
        voice=np.asarray(voices),
        sentence=np.asarray(sentences),
        clip=np.asarray(clip_ids),
        base=np.asarray(base, dtype=bool),
        fold=np.asarray(folds),
        real=np.ones(len(ys), dtype=bool),
    )


def fit_mlp(
    x: np.ndarray,
    y: np.ndarray,
    hidden: int = 64,
    l2: float = 1e-3,
    epochs: int = 30,
    lr: float = 3e-3,
    batch: int = 256,
    seed: int = 0,
    dropout: float = 0.0,
) -> Mlp:
    rng = np.random.default_rng(seed)
    mean = x.mean(axis=0)
    std = x.std(axis=0) + 1e-6
    z = (x - mean) / std
    n, d = z.shape
    params = [
        rng.normal(0.0, 1.0 / np.sqrt(d), (d, hidden)),
        np.zeros(hidden),
        rng.normal(0.0, 1.0 / np.sqrt(hidden), (hidden, N_CLASSES)),
        np.zeros(N_CLASSES),
    ]
    w1, b1, w2, b2 = params
    m = [np.zeros_like(p) for p in params]
    v = [np.zeros_like(p) for p in params]
    onehot = np.eye(N_CLASSES)[y]
    step = 0
    for _ in range(epochs):
        order = rng.permutation(n)
        for lo in range(0, n, batch):
            idx = order[lo : lo + batch]
            xb, yb = z[idx], onehot[idx]
            act = np.tanh(xb @ w1 + b1)
            mask = (rng.random(act.shape) > dropout) / (1.0 - dropout) if dropout > 0.0 else np.ones_like(act)
            h = act * mask
            g_logits = (softmax(h @ w2 + b2) - yb) / len(idx)
            g_pre = (g_logits @ w2.T) * mask * (1.0 - act**2)
            grads = [xb.T @ g_pre + l2 * w1, g_pre.sum(axis=0), h.T @ g_logits + l2 * w2, g_logits.sum(axis=0)]
            step += 1
            for i, (param, grad) in enumerate(zip(params, grads, strict=True)):
                m[i] = 0.9 * m[i] + 0.1 * grad
                v[i] = 0.999 * v[i] + 0.001 * grad * grad
                param -= lr * (m[i] / (1.0 - 0.9**step)) / (np.sqrt(v[i] / (1.0 - 0.999**step)) + 1e-8)
    return Mlp(mean=mean, std=std, w1=w1, b1=b1, w2=w2, b2=b2)


def clip_context(x: np.ndarray, post: np.ndarray, clip: np.ndarray) -> np.ndarray:
    cuts = np.flatnonzero(np.diff(clip)) + 1
    pairs = zip(np.split(x, cuts), np.split(post, cuts), strict=True)
    return np.concatenate([context_features(f, p) for f, p in pairs], axis=0)


def _fit(x: np.ndarray, y: np.ndarray, hp: Hyper, hidden: int, l2: float, epochs: int, dropout: float, seed: int) -> Mlp:
    if hp.device == "cpu":
        return fit_mlp(x, y, hidden, l2, epochs, hp.lr, hp.batch, seed=seed, dropout=dropout)
    from .connected_torch import fit_mlp_torch

    weight = np.array([1.0, 1.0, 1.0, 1.0, hp.neutral_weight]) if hp.neutral_weight != 1.0 else None
    return fit_mlp_torch(x, y, hidden, l2, epochs, hp.lr, hp.batch, seed, dropout, hp.device, weight)


def _fit_acoustic(corpus: Corpus, hp: Hyper, seed: int) -> Mlp:
    return _fit(corpus.x, corpus.y, hp, hp.hidden, hp.l2, hp.epochs, hp.dropout, seed)


def fit_connected(corpus: Corpus, hp: Hyper, seed: int = 0, folds: int = 3) -> ConnectedModel:
    acoustic = _fit_acoustic(corpus, hp, seed)
    if hp.context_hidden <= 0:
        return ConnectedModel(acoustic=acoustic)
    oof = np.zeros((len(corpus.y), N_CLASSES))
    for fold in range(folds):
        held = corpus.fold == fold
        oof[held] = _fit_acoustic(corpus.subset(~held), hp, seed + fold + 1).posteriors(corpus.x[held])
    context = _fit(
        clip_context(corpus.x, oof, corpus.clip),
        corpus.y,
        hp,
        hp.context_hidden,
        hp.context_l2,
        hp.context_epochs,
        hp.context_dropout,
        seed,
    )
    return ConnectedModel(acoustic=acoustic, context=context)


def predict_corpus(model: ConnectedModel, corpus: Corpus) -> np.ndarray:
    post = model.acoustic.posteriors(corpus.x)
    if model.context is None:
        return post
    return model.context.posteriors(clip_context(corpus.x, post, corpus.clip), model.temperature)


def cross_validate(corpus: Corpus, hp: Hyper, held_voices: Sequence[str] = TRAIN_VOICES) -> list[float]:
    scores: list[float] = []
    fold_of = corpus.sentence % len(held_voices)
    for fold, voice in enumerate(held_voices):
        test = (corpus.voice == voice) & (fold_of == fold) & corpus.base
        train = (corpus.voice != voice) & (fold_of != fold)
        model = fit_connected(corpus.subset(train), hp)
        held = corpus.subset(test)
        scores.append(float(np.mean(predict_corpus(model, held).argmax(axis=1) == held.y)))
    return scores


def cross_validate_speakers(corpus: Corpus, hp: Hyper, folds: int = 3) -> tuple[list[float], np.ndarray, np.ndarray]:
    test_rows = corpus.real & corpus.base
    oof = np.zeros((len(corpus.y), N_CLASSES))
    scores: list[float] = []
    for fold in range(folds):
        held_speaker = corpus.real & (corpus.fold == fold)
        model = fit_connected(corpus.subset(~held_speaker), hp, seed=fold)
        test = held_speaker & test_rows
        held = corpus.subset(test)
        post = predict_corpus(model, held)
        oof[test] = post
        scores.append(float(np.mean(post.argmax(axis=1) == held.y)))
    return scores, oof[test_rows], corpus.y[test_rows]


@dataclass
class GroupedCv:
    real_scores: list[float]
    tts_scores: list[float]
    post: np.ndarray
    y: np.ndarray
    real: np.ndarray

    @property
    def real_accuracy(self) -> float:
        return float(np.mean(self.real_scores)) if self.real_scores else 0.0

    @property
    def tts_accuracy(self) -> float:
        return float(np.mean(self.tts_scores)) if self.tts_scores else 0.0

    @property
    def objective(self) -> float:
        parts = [float(np.mean(scores)) for scores in (self.real_scores, self.tts_scores) if scores]
        return float(np.mean(parts)) if parts else 0.0


def voice_folds(voices: Sequence[str], folds: int = 3) -> dict[str, int]:
    return {voice: i % folds for i, voice in enumerate(voices)}


@dataclass
class GroupedFold:
    train: np.ndarray
    real_test: np.ndarray
    tts_test: np.ndarray


class GroupedRows(Protocol):
    voice: np.ndarray
    sentence: np.ndarray
    real: np.ndarray
    fold: np.ndarray
    base: np.ndarray


def grouped_folds(corpus: GroupedRows, tts_voices: Sequence[str] = TRAINING_VOICES, folds: int = 3) -> list[GroupedFold]:
    fold_of_voice = voice_folds(tts_voices, folds)
    tts_fold = np.array([fold_of_voice.get(v, -1) for v in corpus.voice.tolist()])
    sentence_fold = corpus.sentence % folds
    tts = ~corpus.real
    out: list[GroupedFold] = []
    for fold in range(folds):
        held_real = corpus.real & (corpus.fold == fold)
        drop = held_real | (tts & ((tts_fold == fold) | (sentence_fold == fold)))
        out.append(
            GroupedFold(
                train=~drop,
                real_test=held_real & corpus.base,
                tts_test=tts & (tts_fold == fold) & (sentence_fold == fold) & corpus.base,
            )
        )
    return out


def cross_validate_grouped(
    corpus: Corpus, hp: Hyper, tts_voices: Sequence[str] = TRAINING_VOICES, folds: int = 3, seed: int = 0
) -> GroupedCv:
    post = np.zeros((len(corpus.y), N_CLASSES))
    tested = np.zeros(len(corpus.y), dtype=bool)
    real_scores: list[float] = []
    tts_scores: list[float] = []
    for i, fold in enumerate(grouped_folds(corpus, tts_voices, folds)):
        model = fit_connected(corpus.subset(fold.train), hp, seed=seed + i)
        for test, scores in ((fold.real_test, real_scores), (fold.tts_test, tts_scores)):
            if not test.any():
                continue
            sub = corpus.subset(test)
            p = predict_corpus(model, sub)
            post[test] = p
            tested |= test
            scores.append(float(np.mean(p.argmax(axis=1) == sub.y)))
    return GroupedCv(real_scores, tts_scores, post[tested], corpus.y[tested], corpus.real[tested])


def pick_abstain_threshold(conf: np.ndarray, hits: np.ndarray) -> float:
    order = np.argsort(-conf)
    gain = np.cumsum(np.where(hits[order], 1.0, -1.0))
    if len(gain) == 0 or gain.max() <= 0:
        return 0.0
    best = int(np.argmax(gain))
    if best + 1 >= len(order):
        return 0.0
    return float((conf[order[best]] + conf[order[best + 1]]) / 2.0)


def coverage_table(conf: np.ndarray, hits: np.ndarray, thresholds: Sequence[float]) -> list[tuple[float, float, float]]:
    rows: list[tuple[float, float, float]] = []
    for t in thresholds:
        kept = conf >= t
        cover = float(np.mean(kept)) if len(kept) else 0.0
        acc = float(np.mean(hits[kept])) if kept.any() else 0.0
        rows.append((float(t), cover, acc))
    return rows


SOURCE_FILES: tuple[str, ...] = (
    "connected.py",
    "connected_train.py",
    "neural.py",
    "neural_train.py",
    "segmenter.py",
    "phonemes.py",
    "real_corpus.py",
    "curriculum.py",
    "pitch.py",
)


def source_hash(*extra: object) -> str:
    digest = hashlib.sha1()
    package = Path(__file__).resolve().parent
    for name in SOURCE_FILES:
        digest.update((package / name).read_bytes())
    digest.update("|".join(str(e) for e in extra).encode())
    return digest.hexdigest()[:12]
