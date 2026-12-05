from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from .pitch import PitchTrack, VoiceProfile, hz_to_semitones

FEATURE_VERSION = 4
WEIGHTS_PATH = Path(__file__).with_name("connected_weights.json")
CONTOUR_POINTS = 10
N_CLASSES = 5
MIN_CONNECTED_UNITS = 5
WINDOW_POINTS = 32
WINDOW_PRE_S = 0.10
WINDOW_POST_S = 0.30
BLOCKS: tuple[str, ...] = ("shape", "level", "dyn", "prosody", "pos", "ctx", "win", "neut", "spk")


class UnitSpan(Protocol):
    start_idx: int
    end_idx: int
    duration_ms: float
    mean_intensity_db: float
    anchor_s: float


@dataclass
class _Utterance:
    st: np.ndarray
    time_step: float
    ref: float
    scale: float
    slope: float
    t_mean: float


def _unit_values(st: np.ndarray, start: int, end: int) -> tuple[np.ndarray, np.ndarray]:
    seg = st[start:end]
    idx = np.flatnonzero(~np.isnan(seg))
    return idx.astype(np.float64), seg[idx]


def _resample(idx: np.ndarray, vals: np.ndarray, length: int, points: int, fallback: float) -> np.ndarray:
    if len(vals) == 0:
        return np.full(points, fallback)
    if len(vals) == 1:
        return np.full(points, float(vals[0]))
    grid = np.linspace(float(idx[0]), float(idx[-1]), points)
    return np.interp(grid, idx, vals)


def _fit_slope(times: np.ndarray, levels: np.ndarray) -> float:
    if len(times) < 4:
        return 0.0
    keep = np.ones(len(times), dtype=bool)
    slope = 0.0
    for _ in range(3):
        if int(np.sum(keep)) < 3:
            break
        slope, intercept = (float(v) for v in np.polyfit(times[keep], levels[keep], 1))
        resid = levels - (slope * times + intercept)
        limit = 1.4 * float(np.std(resid[keep])) + 0.25
        keep = np.abs(resid) <= limit
    return float(np.clip(slope, -6.0, 1.0))


def _prepare(track: PitchTrack, spans: Sequence[UnitSpan]) -> _Utterance:
    st = track.semitones
    step = track.time_step
    levels, times = [], []
    pool: list[np.ndarray] = []
    for span in spans:
        idx, vals = _unit_values(st, span.start_idx, span.end_idx)
        if len(vals):
            pool.append(vals)
            levels.append(float(np.mean(vals)))
            times.append((span.start_idx + float(np.mean(idx))) * step)
    allv = np.concatenate(pool) if pool else np.array([0.0])
    ref = float(np.median(allv))
    scale = float(np.clip(np.percentile(allv, 92) - np.percentile(allv, 8), 4.0, 14.0))
    slope = _fit_slope(np.asarray(times), np.asarray(levels)) if levels else 0.0
    t_mean = float(np.mean(times)) if times else 0.0
    return _Utterance(st=st, time_step=step, ref=ref, scale=scale, slope=slope, t_mean=t_mean)


def utterance_features(
    track: PitchTrack,
    spans: Sequence[UnitSpan],
    profile: VoiceProfile | None = None,
    blocks: Sequence[str] = BLOCKS,
) -> np.ndarray:
    utt = _prepare(track, spans)
    n = len(spans)
    k = CONTOUR_POINTS
    contours = np.zeros((n, k))
    raw = np.zeros((n, k))
    for i, span in enumerate(spans):
        idx, vals = _unit_values(utt.st, span.start_idx, span.end_idx)
        frames = span.start_idx + idx
        rel = vals - utt.ref
        detr = rel - utt.slope * (frames * utt.time_step - utt.t_mean)
        contours[i] = _resample(idx, detr, span.end_idx - span.start_idx, k, 0.0)
        raw[i] = _resample(idx, rel, span.end_idx - span.start_idx, k, 0.0)
    contours = np.nan_to_num(contours)
    out = _assemble(utt, spans, contours, raw)
    if "win" in blocks:
        out["win"] = _window_block(track, spans, utt)
    if "neut" in blocks:
        out["neut"] = _neutral_block(track, spans, utt)
    out["spk"] = _speaker_block(utt, contours, raw, profile)
    return np.concatenate([out[b] for b in blocks], axis=1)


def _speaker_block(utt: _Utterance, contours: np.ndarray, raw: np.ndarray, profile: VoiceProfile | None) -> np.ndarray:
    n = len(contours)
    if profile is None or not profile.calibrated:
        return np.zeros((n, 5))
    center = float(hz_to_semitones(profile.f0_median_hz))
    span = profile.st_span
    absolute = raw + utt.ref - center
    return np.stack(
        [
            np.ones(n),
            np.full(n, (utt.ref - center) / span),
            absolute.mean(axis=1) / span,
            absolute[:, 0] / span,
            absolute[:, -1] / span,
        ],
        axis=1,
    )


def _neighbour_mean(values: np.ndarray) -> np.ndarray:
    n = len(values)
    total = np.zeros(n)
    count = np.zeros(n)
    for off in (-1, 1):
        j = np.arange(n) + off
        ok = (j >= 0) & (j < n)
        total[ok] += values[j[ok]]
        count[ok] += 1.0
    return np.where(count > 0, total / np.maximum(count, 1.0), values)


def _neutral_block(track: PitchTrack, spans: Sequence[UnitSpan], utt: _Utterance) -> np.ndarray:
    n = len(spans)
    dur = np.array([max(s.duration_ms, 30.0) for s in spans], dtype=np.float64)
    inten = np.array([s.mean_intensity_db for s in spans], dtype=np.float64)
    top = float(np.percentile(track.intensity_db, 95)) if len(track.intensity_db) else 0.0
    peak = np.zeros(n)
    voiced_frac = np.zeros(n)
    f0_std = np.zeros(n)
    f0_rng = np.zeros(n)
    for i, span in enumerate(spans):
        lo, hi = span.start_idx, max(span.end_idx, span.start_idx + 1)
        seg = track.intensity_db[lo:hi]
        peak[i] = (float(np.max(seg)) - top) / 10.0 if len(seg) else -3.0
        _, vals = _unit_values(utt.st, lo, hi)
        voiced_frac[i] = len(vals) / (hi - lo)
        if len(vals) >= 2:
            f0_std[i] = float(np.std(vals))
            f0_rng[i] = float(np.percentile(vals, 90) - np.percentile(vals, 10)) / utt.scale
    rank = np.argsort(np.argsort(dur)) / max(n - 1, 1)
    return np.stack(
        [
            np.log(dur / _neighbour_mean(dur)),
            inten - _neighbour_mean(inten),
            peak,
            peak - _neighbour_mean(peak),
            voiced_frac,
            f0_std,
            f0_rng,
            rank,
        ],
        axis=1,
    )


def _window_block(track: PitchTrack, spans: Sequence[UnitSpan], utt: _Utterance) -> np.ndarray:
    st = track.semitones
    voiced = ~np.isnan(st)
    idx = np.flatnonzero(voiced)
    if len(idx) == 0:
        return np.zeros((len(spans), 3 * WINDOW_POINTS))
    filled = np.interp(np.arange(len(st)), idx, st[idx])
    intensity = track.intensity_db
    top = float(np.percentile(intensity, 95))
    t0 = float(track.times[0])
    offsets = np.linspace(-WINDOW_PRE_S, WINDOW_POST_S, WINDOW_POINTS)
    rows = []
    for span in spans:
        frames = np.clip(np.round((span.anchor_s + offsets - t0) / utt.time_step).astype(int), 0, len(st) - 1)
        rows.append(np.concatenate([filled[frames] - utt.ref, voiced[frames].astype(np.float64), (intensity[frames] - top) / 10.0]))
    return np.asarray(rows)


def _assemble(
    utt: _Utterance,
    spans: Sequence[UnitSpan],
    contours: np.ndarray,
    raw: np.ndarray,
) -> dict[str, np.ndarray]:
    n, k = contours.shape
    dur = np.array([s.duration_ms for s in spans], dtype=np.float64)
    inten = np.array([s.mean_intensity_db for s in spans], dtype=np.float64)
    med_dur = float(np.median(dur)) if n else 1.0
    mean_int = float(np.mean(inten)) if n else 0.0
    means = contours.mean(axis=1)
    shape = contours - means[:, None]
    sec = dur / 1000.0
    x = np.linspace(-1.0, 1.0, k)
    slopes = (shape @ x) / float(x @ x)
    curv = (shape @ (x**2 - np.mean(x**2))) / float(np.sum((x**2 - np.mean(x**2)) ** 2))
    rng = contours.max(axis=1) - contours.min(axis=1)
    out: dict[str, np.ndarray] = {}
    out["shape"] = shape
    out["level"] = np.stack(
        [means, raw.mean(axis=1), contours[:, 0], contours[:, -1], np.full(n, utt.scale), np.full(n, utt.slope)], axis=1
    )
    out["dyn"] = np.stack(
        [slopes, curv, rng, slopes / np.maximum(sec, 0.05), np.argmin(contours, axis=1) / (k - 1.0), np.argmax(contours, axis=1) / (k - 1.0)],
        axis=1,
    )
    out["prosody"] = np.stack([np.log(dur / max(med_dur, 1.0)), inten - mean_int, np.log(np.maximum(dur, 30.0))], axis=1)
    pos = np.arange(n, dtype=np.float64)
    out["pos"] = np.stack([pos / max(n - 1, 1), (pos == 0).astype(float), (pos == n - 1).astype(float), np.full(n, n / 12.0)], axis=1)
    ctx_rows = []
    for i in range(n):
        row: list[float] = []
        for off in (-2, -1, 1, 2):
            j = i + off
            if 0 <= j < n:
                row += [1.0, means[j] - means[i], contours[j, 0] - means[i], contours[j, -1] - means[i], slopes[j], np.log(dur[j] / max(med_dur, 1.0)), inten[j] - mean_int]
            else:
                row += [0.0] * 7
        prev_end = contours[i - 1, -1] if i > 0 else contours[i, 0]
        next_start = contours[i + 1, 0] if i + 1 < n else contours[i, -1]
        row += [contours[i, 0] - prev_end, contours[i, -1] - next_start]
        ctx_rows.append(row)
    out["ctx"] = np.asarray(ctx_rows)
    return out


CONTEXT_OFFSETS: tuple[int, ...] = (-2, -1, 1, 2)
LOG_FLOOR = 1e-4


def softmax(logits: np.ndarray) -> np.ndarray:
    z = logits - logits.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


@dataclass
class Mlp:
    mean: np.ndarray
    std: np.ndarray
    w1: np.ndarray
    b1: np.ndarray
    w2: np.ndarray
    b2: np.ndarray

    def posteriors(self, feats: np.ndarray, temperature: float = 1.0) -> np.ndarray:
        z = (feats - self.mean) / self.std
        h = np.tanh(z @ self.w1 + self.b1)
        return softmax((h @ self.w2 + self.b2) / temperature)

    def to_dict(self) -> dict[str, Any]:
        return {k: np.round(getattr(self, k), 4).tolist() for k in ("mean", "std", "w1", "b1", "w2", "b2")}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Mlp:
        return cls(**{k: np.asarray(d[k], dtype=np.float64) for k in ("mean", "std", "w1", "b1", "w2", "b2")})


def context_features(feats: np.ndarray, post: np.ndarray) -> np.ndarray:
    logp = np.log(np.clip(post, LOG_FLOOR, 1.0))
    n = len(logp)
    cols = [feats, logp]
    for off in CONTEXT_OFFSETS:
        j = np.arange(n) + off
        present = ((j >= 0) & (j < n)).astype(np.float64)[:, None]
        cols.append(logp[np.clip(j, 0, max(n - 1, 0))] * present)
        cols.append(present)
    return np.concatenate(cols, axis=1)


@dataclass
class ConnectedModel:
    acoustic: Mlp
    context: Mlp | None = None
    temperature: float = 1.0
    version: int = FEATURE_VERSION
    blocks: tuple[str, ...] = BLOCKS
    abstain_below: float = 0.0

    def posteriors(self, feats: np.ndarray) -> np.ndarray:
        post = self.acoustic.posteriors(feats)
        if self.context is None:
            return post
        return self.context.posteriors(context_features(feats, post), self.temperature)

    def to_json(self) -> str:
        data = {
            "version": self.version,
            "blocks": list(self.blocks),
            "temperature": self.temperature,
            "abstain_below": self.abstain_below,
            "acoustic": self.acoustic.to_dict(),
            "context": self.context.to_dict() if self.context is not None else None,
        }
        return json.dumps(data, separators=(",", ":"))

    @classmethod
    def from_json(cls, text: str) -> ConnectedModel:
        d = json.loads(text)
        return cls(
            acoustic=Mlp.from_dict(d["acoustic"]),
            context=Mlp.from_dict(d["context"]) if d.get("context") else None,
            temperature=float(d["temperature"]),
            version=int(d["version"]),
            blocks=tuple(d["blocks"]),
            abstain_below=float(d.get("abstain_below", 0.0)),
        )


@lru_cache(maxsize=1)
def load_model() -> ConnectedModel | None:
    if not WEIGHTS_PATH.is_file():
        return None
    model = ConnectedModel.from_json(WEIGHTS_PATH.read_text(encoding="utf-8"))
    return model if model.version == FEATURE_VERSION else None


def connected_available() -> bool:
    return load_model() is not None


def confidence(post: np.ndarray) -> np.ndarray:
    return np.max(post, axis=-1)


def abstain_threshold() -> float:
    model = load_model()
    return model.abstain_below if model is not None else 0.0



def predict_posteriors(
    track: PitchTrack,
    spans: Sequence[UnitSpan],
    profile: VoiceProfile | None = None,
) -> np.ndarray:
    model = load_model()
    if model is None or len(spans) < MIN_CONNECTED_UNITS:
        raise RuntimeError(
            f"connected model needs weights (run scripts/train_connected.py) and at least {MIN_CONNECTED_UNITS} units"
        )
    feats = utterance_features(track, spans, profile, blocks=model.blocks)
    return model.posteriors(feats)


SCORE_GAMMA = 0.5


def candidate_scores(post: np.ndarray) -> np.ndarray:
    return 100.0 * np.clip(post, 0.0, 1.0) ** SCORE_GAMMA
