from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from .connected import MIN_CONNECTED_UNITS, UnitSpan, utterance_features
from .pitch import PitchTrack, VoiceProfile, hz_to_semitones

NEURAL_VERSION = 1
FRAME_HOP = 2
FRAME_CHANNELS = 10
SPAN_POSITIONS: tuple[float, ...] = (0.15, 0.5, 0.85)
NEURAL_WEIGHTS_PATH = Path(__file__).with_name("neural_weights.npz")
SHORT_WEIGHTS_PATH = Path(__file__).with_name("neural_short_weights.npz")


def _pool(values: np.ndarray, frames: int) -> np.ndarray:
    if len(values) == 0:
        return np.zeros(frames)
    pad = frames * FRAME_HOP - len(values)
    return np.concatenate([values, np.repeat(values[-1:], pad)]).reshape(frames, FRAME_HOP).mean(axis=1)


def frame_spans(spans: Sequence[UnitSpan], frames: int) -> np.ndarray:
    out = np.zeros((len(spans), 2), dtype=np.int64)
    for i, span in enumerate(spans):
        end = min(frames, max(span.start_idx // FRAME_HOP + 1, (span.end_idx + FRAME_HOP - 1) // FRAME_HOP))
        out[i] = (min(span.start_idx // FRAME_HOP, end - 1), end)
    return out


def frame_features(
    track: PitchTrack, spans: Sequence[UnitSpan], profile: VoiceProfile | None = None
) -> tuple[np.ndarray, np.ndarray]:
    st = np.asarray(track.semitones, dtype=np.float64)
    voiced = ~np.isnan(st)
    lo = spans[0].start_idx if spans else 0
    hi = max(spans[-1].end_idx, lo + 1) if spans else len(st)
    inside_speech = st[lo:hi]
    vals = inside_speech[~np.isnan(inside_speech)]
    if len(vals) == 0:
        vals = st[voiced] if voiced.any() else np.zeros(1)
    ref = float(np.median(vals))
    idx = np.flatnonzero(voiced)
    filled = np.interp(np.arange(len(st)), idx, st[idx]) if len(idx) else np.full(len(st), ref)
    intensity = np.asarray(track.intensity_db, dtype=np.float64)
    top = float(np.percentile(intensity, 95)) if len(intensity) else 0.0
    frames = max(1, (len(st) + FRAME_HOP - 1) // FRAME_HOP)
    level = _pool(filled - ref, frames)
    energy = _pool(intensity - top, frames) / 10.0
    calibrated = profile is not None and profile.calibrated
    speaker = np.zeros(frames)
    if profile is not None and calibrated:
        speaker = _pool(filled - float(hz_to_semitones(profile.f0_median_hz)), frames) / profile.st_span
    bounds = frame_spans(spans, frames)
    inside = np.zeros(frames)
    onset = np.zeros(frames)
    for start, end in bounds:
        inside[start:end] = 1.0
        onset[start] = 1.0
    x = np.stack(
        [
            level / 6.0,
            _pool(voiced.astype(np.float64), frames),
            _pool(np.where(voiced, st - ref, 0.0), frames) / 6.0,
            np.gradient(level) if frames > 1 else np.zeros(frames),
            energy,
            np.gradient(energy) if frames > 1 else np.zeros(frames),
            speaker,
            np.full(frames, 1.0 if calibrated else 0.0),
            inside,
            onset,
        ],
        axis=1,
    )
    return x.astype(np.float32), bounds


def _conv_matrix(weight: np.ndarray) -> np.ndarray:
    out_ch, in_ch, width = weight.shape
    return np.ascontiguousarray(weight.astype(np.float32).transpose(2, 1, 0).reshape(width * in_ch, out_ch))


def _conv_same(x: np.ndarray, matrix: np.ndarray, bias: np.ndarray, dilation: int) -> np.ndarray:
    n = x.shape[0]
    pad = 2 * dilation
    padded = np.pad(x, ((pad, pad), (0, 0)))
    cols = np.concatenate([padded[k * dilation : k * dilation + n] for k in range(5)], axis=1)
    return cols @ matrix + bias


@dataclass
class NeuralModel:
    dilations: tuple[int, ...]
    use_hand: bool
    hand_mean: np.ndarray
    hand_std: np.ndarray
    abstain_below: float
    convs: list[tuple[np.ndarray, np.ndarray]]
    fc: tuple[np.ndarray, np.ndarray]
    ctx: tuple[np.ndarray, np.ndarray]
    out: tuple[np.ndarray, np.ndarray]
    edge_flags: int = 0
    contour_inputs: int = 0

    @classmethod
    def from_arrays(cls, a: dict[str, np.ndarray]) -> NeuralModel:
        dilations = tuple(int(d) for d in a["dilations"])
        f32 = np.float32
        return cls(
            dilations=dilations,
            use_hand=bool(a["use_hand"]),
            hand_mean=np.asarray(a["hand_mean"], dtype=f32),
            hand_std=np.asarray(a["hand_std"], dtype=f32),
            abstain_below=float(a["abstain_below"]),
            convs=[
                (_conv_matrix(a[f"conv{i}_w"]), np.asarray(a[f"conv{i}_b"], dtype=f32)) for i in range(len(dilations))
            ],
            fc=(np.ascontiguousarray(a["fc_w"].astype(f32).T), np.asarray(a["fc_b"], dtype=f32)),
            ctx=(_conv_matrix(a["ctx_w"]), np.asarray(a["ctx_b"], dtype=f32)),
            out=(np.ascontiguousarray(a["out_w"].astype(f32).T), np.asarray(a["out_b"], dtype=f32)),
            edge_flags=int(a["edge_flags"]) if "edge_flags" in a else 0,
            contour_inputs=int(a["contour_inputs"]) if "contour_inputs" in a else 0,
        )

    def posteriors(
        self, frames: np.ndarray, spans: np.ndarray, hand: np.ndarray | None = None, contour: np.ndarray | None = None
    ) -> np.ndarray:
        h = np.asarray(frames, dtype=np.float32)
        for (matrix, bias), dilation in zip(self.convs, self.dilations, strict=True):
            h = np.maximum(_conv_same(h, matrix, bias, dilation), 0.0)
        total = h.shape[0]
        csum = np.concatenate(
            [np.zeros((1, h.shape[1]), dtype=np.float32), np.cumsum(h, axis=0, dtype=np.float64).astype(np.float32)]
        )
        start = spans[:, 0]
        end = spans[:, 1]
        count = np.maximum(end - start, 1).astype(np.float32)[:, None]
        parts = [(csum[end] - csum[start]) / count]
        length = np.maximum(end - start, 1)
        for r in SPAN_POSITIONS:
            at = np.clip(start + np.round(r * (length - 1).astype(np.float32)).astype(np.int64), 0, total - 1)
            parts.append(h[at])
        if self.use_hand:
            if hand is None:
                raise ValueError("this model needs the utterance hand features")
            if self.edge_flags:
                hand = np.concatenate([hand, np.zeros((len(hand), self.edge_flags))], axis=1)
            if self.contour_inputs:
                if contour is None or contour.shape != (len(hand), self.contour_inputs):
                    raise ValueError(f"this model needs {self.contour_inputs} contour scores per unit")
                hand = np.concatenate([hand, contour, np.ones((len(hand), 1))], axis=1)
            parts.append(((hand - self.hand_mean) / self.hand_std).astype(np.float32))
        z = np.tanh(np.concatenate(parts, axis=1) @ self.fc[0] + self.fc[1])
        c = np.maximum(_conv_same(z, self.ctx[0], self.ctx[1], 1), 0.0)
        logits = np.concatenate([z, c], axis=1) @ self.out[0] + self.out[1]
        logits = logits - logits.max(axis=1, keepdims=True)
        e = np.exp(logits.astype(np.float64))
        return e / e.sum(axis=1, keepdims=True)


@lru_cache(maxsize=1)
def load_neural() -> NeuralModel | None:
    if not NEURAL_WEIGHTS_PATH.is_file():
        return None
    with np.load(NEURAL_WEIGHTS_PATH, allow_pickle=False) as data:
        arrays = {k: data[k] for k in data.files}
    return NeuralModel.from_arrays(arrays) if int(arrays["version"]) == NEURAL_VERSION else None


def neural_available() -> bool:
    return load_neural() is not None


def neural_abstain_threshold() -> float:
    model = load_neural()
    return model.abstain_below if model is not None else 0.0


@dataclass
class NeuralEnsemble:
    members: list[NeuralModel]
    abstain_below: float

    def posteriors(
        self, frames: np.ndarray, spans: np.ndarray, hand: np.ndarray | None = None, contour: np.ndarray | None = None
    ) -> np.ndarray:
        return np.mean([m.posteriors(frames, spans, hand, contour) for m in self.members], axis=0)

    @property
    def use_hand(self) -> bool:
        return any(m.use_hand for m in self.members)

    @property
    def contour_inputs(self) -> int:
        return max(m.contour_inputs for m in self.members)

    @classmethod
    def from_arrays(cls, a: dict[str, np.ndarray]) -> NeuralEnsemble:
        count = int(a["members"])
        members = [
            NeuralModel.from_arrays({k[len(f"m{i}_") :]: v for k, v in a.items() if k.startswith(f"m{i}_")})
            for i in range(count)
        ]
        return cls(members=members, abstain_below=float(a["abstain_below"]))


@lru_cache(maxsize=1)
def load_short() -> NeuralEnsemble | None:
    if not SHORT_WEIGHTS_PATH.is_file():
        return None
    with np.load(SHORT_WEIGHTS_PATH, allow_pickle=False) as data:
        arrays = {k: data[k] for k in data.files}
    return NeuralEnsemble.from_arrays(arrays) if int(arrays["version"]) == NEURAL_VERSION else None


def short_available() -> bool:
    return load_short() is not None


def short_abstain_threshold() -> float:
    model = load_short()
    return model.abstain_below if model is not None else 0.0


def short_contour_inputs() -> int:
    model = load_short()
    return model.contour_inputs if model is not None else 0


def predict_short(
    track: PitchTrack,
    spans: Sequence[UnitSpan],
    profile: VoiceProfile | None = None,
    contour: np.ndarray | None = None,
) -> np.ndarray:
    model = load_short()
    if model is None or not 1 <= len(spans) < MIN_CONNECTED_UNITS:
        raise RuntimeError(
            f"short-item model needs weights (run scripts/train_short.py) and 1 to {MIN_CONNECTED_UNITS - 1} units"
        )
    frames, bounds = frame_features(track, spans, profile)
    hand = utterance_features(track, spans, profile) if model.use_hand else None
    return model.posteriors(frames, bounds, hand, contour)


def predict_neural(track: PitchTrack, spans: Sequence[UnitSpan], profile: VoiceProfile | None = None) -> np.ndarray:
    model = load_neural()
    if model is None or len(spans) < MIN_CONNECTED_UNITS:
        raise RuntimeError(
            f"neural model needs weights (run scripts/train_neural.py) and at least {MIN_CONNECTED_UNITS} units"
        )
    frames, bounds = frame_features(track, spans, profile)
    hand = utterance_features(track, spans, profile) if model.use_hand else None
    return model.posteriors(frames, bounds, hand)
