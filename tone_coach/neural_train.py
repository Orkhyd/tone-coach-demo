from __future__ import annotations

import dataclasses
import os
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .connected import N_CLASSES, utterance_features
from .connected_train import (
    BASE_VARIANT,
    RANGE_FACTORS,
    REAL_PROFILE_RATE,
    ClipRecord,
    real_segments,
    record_segments,
    scale_range,
    speaker_fold,
    train_items,
)
from .curriculum import DrillItem
from .neural import FRAME_CHANNELS, NEURAL_VERSION, SPAN_POSITIONS, frame_features
from .pitch import PitchTrack, VoiceProfile
from .real_corpus import EVAL_SPEAKERS, RealClip, clip_rng, expand
from .scorer import blind_tone_scores
from .segmenter import SyllableSegment, segment_short
from .short_corpus import SynthClip, WindowClip, WordRecord, word_items


@dataclass(frozen=True)
class NeuralHyper:
    channels: int = 64
    dilations: tuple[int, ...] = (1, 2, 4, 8)
    hidden: int = 256
    context: int = 128
    dropout: float = 0.2
    epochs: int = 10
    batch: int = 64
    lr: float = 2e-3
    weight_decay: float = 1e-2
    neutral_weight: float = 1.0
    use_hand: bool = True
    tts_repeat: int = 1
    edge_flags: int = 0
    contour_inputs: int = 0
    device: str = "cuda"


@dataclass
class ClipSet:
    frames: list[np.ndarray] = field(default_factory=list)
    spans: list[np.ndarray] = field(default_factory=list)
    hand: list[np.ndarray] = field(default_factory=list)
    labels: list[np.ndarray] = field(default_factory=list)
    voice: np.ndarray = field(default_factory=lambda: np.array([], dtype=str))
    sentence: np.ndarray = field(default_factory=lambda: np.array([], dtype=np.int64))
    base: np.ndarray = field(default_factory=lambda: np.array([], dtype=bool))
    fold: np.ndarray = field(default_factory=lambda: np.array([], dtype=np.int64))
    real: np.ndarray = field(default_factory=lambda: np.array([], dtype=bool))

    def __len__(self) -> int:
        return len(self.frames)


@dataclass
class _Builder:
    frames: list[np.ndarray] = field(default_factory=list)
    spans: list[np.ndarray] = field(default_factory=list)
    hand: list[np.ndarray] = field(default_factory=list)
    labels: list[np.ndarray] = field(default_factory=list)
    meta: list[tuple[str, int, bool, int, bool]] = field(default_factory=list)

    def add(
        self,
        track: PitchTrack,
        segments: list[SyllableSegment],
        profile: VoiceProfile | None,
        tones: Sequence[int],
        meta: tuple[str, int, bool, int, bool],
        edges: tuple[float, float] | None = None,
        contour: bool = False,
    ) -> None:
        frames, spans = frame_features(track, segments, profile)
        self.frames.append(frames)
        self.spans.append(spans)
        hand = utterance_features(track, segments, profile)
        if edges is not None:
            hand = np.concatenate([hand, np.tile(np.asarray(edges, dtype=np.float64), (len(hand), 1))], axis=1)
        if contour:
            scores = blind_tone_scores(track, segments, profile)
            hand = np.concatenate([hand, scores, np.ones((len(hand), 1))], axis=1)
        self.hand.append(hand.astype(np.float32))
        self.labels.append(np.asarray(tones, dtype=np.int64) - 1)
        self.meta.append(meta)

    def build(self) -> ClipSet:
        return ClipSet(
            frames=self.frames,
            spans=self.spans,
            hand=self.hand,
            labels=self.labels,
            voice=np.array([m[0] for m in self.meta], dtype=str),
            sentence=np.array([m[1] for m in self.meta], dtype=np.int64),
            base=np.array([m[2] for m in self.meta], dtype=bool),
            fold=np.array([m[3] for m in self.meta], dtype=np.int64),
            real=np.array([m[4] for m in self.meta], dtype=bool),
        )


def real_clipset(clips: Sequence[RealClip], items: dict[str, DrillItem], seed: int = 0) -> ClipSet:
    forbidden = sorted({c.speaker for c in clips} & set(EVAL_SPEAKERS))
    if forbidden:
        raise ValueError(f"held-out AISHELL-3 eval speakers cannot enter a training corpus: {forbidden}")
    builder = _Builder()
    for clip in clips:
        item = items.get(clip.utt_id)
        found = real_segments(clip, item) if item is not None else None
        if item is None or found is None:
            continue
        track, segments = found
        rng = clip_rng("corpus", clip.utt_id, clip.kind, seed)
        factor = float(rng.choice(RANGE_FACTORS))
        use_profile = bool(rng.random() < REAL_PROFILE_RATE)
        base = clip.clean and factor == 1.0 and use_profile
        meta = (clip.speaker, int(clip.utt_id[3:]), base, speaker_fold(clip.speaker), True)
        builder.add(scale_range(track, factor), segments, clip.profile if use_profile else None, item.spoken_tones, meta)
    return builder.build()


def tts_clipset(records: Sequence[ClipRecord]) -> ClipSet:
    items = train_items()
    builder = _Builder()
    clip_id = 0
    for record in records:
        item = items[record.sentence]
        segments = record_segments(record, item)
        if segments is None:
            continue
        is_base = (record.rate, record.pitch) == BASE_VARIANT
        for copy, factor in enumerate(RANGE_FACTORS):
            profile = record.profile if copy == 0 or (clip_id + copy) % 2 else None
            meta = (record.voice, record.sentence, is_base and factor == 1.0, (record.sentence // 3) % 3, False)
            builder.add(scale_range(record.track, factor), segments, profile, item.spoken_tones, meta)
            clip_id += 1
    return builder.build()


def window_clipset(windows: Sequence[WindowClip], seed: int = 0, contour: bool = False) -> ClipSet:
    forbidden = sorted({w.speaker for w in windows} & set(EVAL_SPEAKERS))
    if forbidden:
        raise ValueError(f"held-out AISHELL-3 eval speakers cannot enter a training corpus: {forbidden}")
    builder = _Builder()
    for w in windows:
        tones = w.tones
        if tones[0] == 5:
            continue
        track = expand(w.track)
        segments = segment_short(track, len(tones))
        if segments is None:
            continue
        rng = clip_rng("short-corpus", w.key, w.kind, seed)
        factor = float(rng.choice(RANGE_FACTORS))
        use_profile = bool(rng.random() < REAL_PROFILE_RATE)
        base = w.clean and factor == 1.0 and use_profile
        meta = (w.speaker, int(w.utt_id[3:]), base, speaker_fold(w.speaker), True)
        profile = w.profile if use_profile else None
        builder.add(scale_range(track, factor), segments, profile, tones, meta, w.cut_flags, contour)
    return builder.build()


def word_clipset(records: Sequence[WordRecord], contour: bool = False) -> ClipSet:
    items = word_items()
    builder = _Builder()
    clip_id = 0
    for record in records:
        item = items[record.word]
        track = expand(record.track)
        segments = segment_short(track, len(item.syllables))
        if segments is None:
            continue
        is_base = (record.rate, record.pitch) == BASE_VARIANT
        for copy, factor in enumerate(RANGE_FACTORS):
            profile = record.profile if copy == 0 or (clip_id + copy) % 2 else None
            meta = (record.voice, record.word, is_base and factor == 1.0, (record.word // 3) % 3, False)
            builder.add(scale_range(track, factor), segments, profile, item.spoken_tones, meta, (0.0, 0.0), contour)
            clip_id += 1
    return builder.build()


def synth_clipset(clips: Sequence[SynthClip], contour: bool = False) -> ClipSet:
    builder = _Builder()
    for clip in clips:
        track = expand(clip.track)
        segments = segment_short(track, len(clip.tones))
        if segments is None:
            continue
        meta = ("synth", clip.index, False, -1, False)
        builder.add(track, segments, clip.profile, clip.tones, meta, (0.0, 0.0), contour)
    return builder.build()


def with_edge_columns(cs: ClipSet, count: int) -> ClipSet:
    return dataclasses.replace(
        cs, hand=[np.concatenate([h, np.zeros((len(h), count), np.float32)], axis=1) for h in cs.hand]
    )


def merge_clipsets(parts: Sequence[ClipSet]) -> ClipSet:
    return ClipSet(
        frames=[f for p in parts for f in p.frames],
        spans=[s for p in parts for s in p.spans],
        hand=[h for p in parts for h in p.hand],
        labels=[y for p in parts for y in p.labels],
        voice=np.concatenate([p.voice for p in parts]),
        sentence=np.concatenate([p.sentence for p in parts]),
        base=np.concatenate([p.base for p in parts]),
        fold=np.concatenate([p.fold for p in parts]),
        real=np.concatenate([p.real for p in parts]),
    )


def save_clipset(path: Path, cs: ClipSet) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.stem + ".tmp.npz")
    np.savez(
        tmp,
        frames=np.concatenate(cs.frames),
        frame_off=np.concatenate([[0], np.cumsum([len(f) for f in cs.frames])]),
        spans=np.concatenate(cs.spans),
        hand=np.concatenate(cs.hand),
        labels=np.concatenate(cs.labels),
        syl_off=np.concatenate([[0], np.cumsum([len(s) for s in cs.spans])]),
        voice=cs.voice,
        sentence=cs.sentence,
        base=cs.base,
        fold=cs.fold,
        real=cs.real,
    )
    tmp.replace(path)


def load_clipset(path: Path) -> ClipSet:
    with np.load(path, allow_pickle=False) as d:
        fo, so = d["frame_off"], d["syl_off"]
        frames, spans, hand, labels = d["frames"], d["spans"], d["hand"], d["labels"]
        n = len(fo) - 1
        return ClipSet(
            frames=[frames[fo[i] : fo[i + 1]] for i in range(n)],
            spans=[spans[so[i] : so[i + 1]] for i in range(n)],
            hand=[hand[so[i] : so[i + 1]] for i in range(n)],
            labels=[labels[so[i] : so[i + 1]] for i in range(n)],
            voice=d["voice"],
            sentence=d["sentence"],
            base=d["base"],
            fold=d["fold"],
            real=d["real"],
        )


@dataclass
class HandScaler:
    mean: np.ndarray
    std: np.ndarray

    @classmethod
    def fit(cls, cs: ClipSet, idx: np.ndarray, sample: int = 20000) -> HandScaler:
        step = max(1, len(idx) // sample)
        rows = np.concatenate([cs.hand[i] for i in idx[::step]])
        return cls(rows.mean(axis=0), rows.std(axis=0) + 1e-6)


def _torch() -> Any:
    os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")
    import torch

    return torch


def build_net(hp: NeuralHyper, hand_dim: int) -> Any:
    torch = _torch()
    nn = torch.nn
    F = torch.nn.functional

    class Net(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            convs = []
            c = FRAME_CHANNELS
            for d in hp.dilations:
                convs.append(nn.Conv1d(c, hp.channels, 5, dilation=d, padding=2 * d))
                c = hp.channels
            self.convs = nn.ModuleList(convs)
            pooled = hp.channels * (1 + len(SPAN_POSITIONS)) + (hand_dim if hp.use_hand else 0)
            self.fc = nn.Linear(pooled, hp.hidden)
            self.ctx = nn.Conv1d(hp.hidden, hp.context, 5, padding=2)
            self.out = nn.Linear(hp.hidden + hp.context, N_CLASSES)
            self.drop = nn.Dropout(hp.dropout)

        def forward(self, x: Any, frame_mask: Any, spans: Any, syl_mask: Any, hand: Any) -> Any:
            h = x.transpose(1, 2)
            for conv in self.convs:
                h = F.relu(conv(h)) * frame_mask[:, None, :]
            h = h.transpose(1, 2)
            t = h.shape[1]
            grid = torch.arange(t, device=x.device)
            inside = ((grid[None, None, :] >= spans[..., :1]) & (grid[None, None, :] < spans[..., 1:])).float()
            parts = [inside @ h / inside.sum(-1, keepdim=True).clamp(min=1.0)]
            length = (spans[..., 1] - spans[..., 0]).clamp(min=1)
            for r in SPAN_POSITIONS:
                at = (spans[..., 0] + (r * (length - 1).float()).round().long()).clamp(0, t - 1)
                parts.append(torch.gather(h, 1, at[..., None].expand(-1, -1, h.shape[2])))
            if hp.use_hand:
                parts.append(hand)
            z = torch.tanh(self.fc(self.drop(torch.cat(parts, -1)))) * syl_mask[..., None]
            c = F.relu(self.ctx(self.drop(z).transpose(1, 2))).transpose(1, 2)
            return self.out(self.drop(torch.cat([z, c], -1)))

    return Net()


def _batches(
    cs: ClipSet, idx: np.ndarray, size: int, scaler: HandScaler, device: str, rng: np.random.Generator | None
) -> Iterator[tuple[tuple[Any, ...], np.ndarray]]:
    torch = _torch()
    order = idx[np.argsort([len(cs.frames[i]) for i in idx], kind="stable")]
    chunks = [order[i : i + size] for i in range(0, len(order), size)]
    if rng is not None:
        rng.shuffle(chunks)
    for chunk in chunks:
        t = max(len(cs.frames[i]) for i in chunk)
        s = max(len(cs.spans[i]) for i in chunk)
        x = np.zeros((len(chunk), t, FRAME_CHANNELS), np.float32)
        frame_mask = np.zeros((len(chunk), t), np.float32)
        spans = np.zeros((len(chunk), s, 2), np.int64)
        syl_mask = np.zeros((len(chunk), s), np.float32)
        hand = np.zeros((len(chunk), s, len(scaler.mean)), np.float32)
        y = np.full((len(chunk), s), -100, np.int64)
        for j, i in enumerate(chunk):
            n_t, n_s = len(cs.frames[i]), len(cs.spans[i])
            x[j, :n_t] = cs.frames[i]
            frame_mask[j, :n_t] = 1.0
            spans[j, :n_s] = cs.spans[i]
            syl_mask[j, :n_s] = 1.0
            hand[j, :n_s] = (cs.hand[i] - scaler.mean) / scaler.std
            y[j, :n_s] = cs.labels[i]
        tensors = tuple(torch.as_tensor(a, device=device) for a in (x, frame_mask, spans, syl_mask, hand, y))
        yield tensors, chunk


@dataclass
class TrainedNet:
    net: Any
    scaler: HandScaler
    hp: NeuralHyper


def fit_net(cs: ClipSet, idx: np.ndarray, hp: NeuralHyper, seed: int = 0) -> TrainedNet:
    torch = _torch()
    F = torch.nn.functional
    torch.use_deterministic_algorithms(True, warn_only=True)
    torch.backends.cudnn.benchmark = False
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    scaler = HandScaler.fit(cs, idx)
    if hp.tts_repeat > 1:
        idx = np.concatenate([idx, *[idx[~cs.real[idx]]] * (hp.tts_repeat - 1)])
    net = build_net(hp, len(scaler.mean)).to(hp.device)
    opt = torch.optim.AdamW(net.parameters(), lr=hp.lr, weight_decay=hp.weight_decay)
    steps = hp.epochs * ((len(idx) + hp.batch - 1) // hp.batch)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=hp.lr, total_steps=steps, pct_start=0.1)
    weight = torch.tensor([1.0, 1.0, 1.0, 1.0, hp.neutral_weight], dtype=torch.float32, device=hp.device)
    for _ in range(hp.epochs):
        net.train()
        for (x, fm, sp, sm, hd, y), _ in _batches(cs, idx, hp.batch, scaler, hp.device, rng):
            loss = F.cross_entropy(net(x, fm, sp, sm, hd).reshape(-1, N_CLASSES), y.reshape(-1), weight=weight, ignore_index=-100)
            opt.zero_grad(set_to_none=True)
            loss.backward()
            opt.step()
            sched.step()
    net.eval()
    return TrainedNet(net, scaler, hp)


def predict_net(model: TrainedNet, cs: ClipSet, idx: np.ndarray, batch: int = 256) -> dict[int, np.ndarray]:
    torch = _torch()
    out: dict[int, np.ndarray] = {}
    model.net.eval()
    with torch.no_grad():
        for (x, fm, sp, sm, hd, _), chunk in _batches(cs, idx, batch, model.scaler, model.hp.device, None):
            post = torch.softmax(model.net(x, fm, sp, sm, hd), -1).cpu().numpy()
            for j, i in enumerate(chunk):
                out[int(i)] = post[j, : len(cs.spans[i])].astype(np.float64)
    return out


def export_arrays(model: TrainedNet, abstain_below: float = 0.0) -> dict[str, np.ndarray]:
    state = {k: v.detach().cpu().numpy() for k, v in model.net.state_dict().items()}
    arrays: dict[str, np.ndarray] = {
        "version": np.array(NEURAL_VERSION),
        "dilations": np.array(model.hp.dilations, dtype=np.int64),
        "use_hand": np.array(model.hp.use_hand),
        "hand_mean": model.scaler.mean.astype(np.float32),
        "hand_std": model.scaler.std.astype(np.float32),
        "abstain_below": np.array(abstain_below, dtype=np.float64),
    }
    if model.hp.edge_flags:
        arrays["edge_flags"] = np.array(model.hp.edge_flags)
    if model.hp.contour_inputs:
        arrays["contour_inputs"] = np.array(model.hp.contour_inputs)
    for i in range(len(model.hp.dilations)):
        arrays[f"conv{i}_w"] = state[f"convs.{i}.weight"].astype(np.float16)
        arrays[f"conv{i}_b"] = state[f"convs.{i}.bias"].astype(np.float32)
    for name in ("fc", "ctx", "out"):
        arrays[f"{name}_w"] = state[f"{name}.weight"].astype(np.float16)
        arrays[f"{name}_b"] = state[f"{name}.bias"].astype(np.float32)
    return arrays


def export_members(models: Sequence[TrainedNet], abstain_below: float) -> dict[str, np.ndarray]:
    arrays: dict[str, np.ndarray] = {
        "version": np.array(NEURAL_VERSION),
        "members": np.array(len(models)),
        "abstain_below": np.array(abstain_below, dtype=np.float64),
    }
    for m, model in enumerate(models):
        arrays.update({f"m{m}_{k}": v for k, v in export_arrays(model, abstain_below).items()})
    return arrays


def save_weights(path: Path, arrays: dict[str, np.ndarray]) -> None:
    tmp = path.with_name(path.stem + ".tmp.npz")
    payload: dict[str, Any] = dict(arrays)
    np.savez_compressed(tmp, **payload)
    tmp.replace(path)
