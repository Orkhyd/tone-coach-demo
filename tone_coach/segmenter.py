from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.ndimage import gaussian_filter1d, maximum_filter1d, minimum_filter1d

from .curriculum import SyllableSpec
from .pitch import PitchTrack


@dataclass
class SyllableSegment:
    index: int
    start_idx: int
    end_idx: int
    start_s: float
    end_s: float
    duration_ms: float
    mean_intensity_db: float
    voiced_count: int
    anchor_s: float = 0.0


def _sustained_gap(intensity: np.ndarray | None, prev_end: int, next_start: int, max_drop_db: float) -> bool:
    if intensity is None or next_start <= prev_end:
        return False
    gap_floor = float(np.min(intensity[prev_end:next_start]))
    before = float(np.mean(intensity[max(0, prev_end - 5) : prev_end]))
    after = float(np.mean(intensity[next_start : next_start + 5]))
    return gap_floor >= min(before, after) - max_drop_db


def _find_voiced_islands(
    voiced: np.ndarray,
    time_step: float,
    merge_gap_ms: float = 35.0,
    min_island_ms: float = 40.0,
    intensity: np.ndarray | None = None,
    sustained_gap_ms: float = 150.0,
    sustained_drop_db: float = 6.0,
) -> list[tuple[int, int]]:
    n = len(voiced)
    if n == 0 or not np.any(voiced):
        return []

    raw: list[tuple[int, int]] = []
    i = 0
    while i < n:
        if not voiced[i]:
            i += 1
            continue
        j = i
        while j < n and voiced[j]:
            j += 1
        raw.append((i, j))
        i = j

    max_gap_frames = max(1, int(round((merge_gap_ms / 1000.0) / time_step)))
    sustained_frames = int(round((sustained_gap_ms / 1000.0) / time_step))
    merged: list[tuple[int, int]] = [raw[0]]
    for s, e in raw[1:]:
        prev_s, prev_e = merged[-1]
        gap = s - prev_e
        if gap <= max_gap_frames or (
            gap <= sustained_frames and _sustained_gap(intensity, prev_e, s, sustained_drop_db)
        ):
            merged[-1] = (prev_s, e)
        else:
            merged.append((s, e))

    min_frames = max(2, int(round((min_island_ms / 1000.0) / time_step)))
    filtered = [(s, e) for s, e in merged if (e - s) >= min_frames]
    return filtered if filtered else [max(merged, key=lambda x: x[1] - x[0])]


def _choose_split_point(
    track: PitchTrack,
    start_idx: int,
    end_idx: int,
    expected_ratio: float = 0.5,
) -> int:
    length = end_idx - start_idx
    if length < 10:
        return start_idx + length // 2

    lo = start_idx + max(3, int(round(length * max(0.22, expected_ratio - 0.25))))
    hi = start_idx + min(length - 3, int(round(length * min(0.82, expected_ratio + 0.25))))
    if lo >= hi:
        return start_idx + int(round(length * expected_ratio))

    seg_int = track.intensity_db[start_idx:end_idx]
    smooth_int = gaussian_filter1d(seg_int, sigma=2.0)

    sub_int = smooth_int[lo - start_idx : hi - start_idx]
    int_range = float(np.max(smooth_int) - np.min(smooth_int)) + 1e-6
    valley_score = (float(np.max(smooth_int)) - sub_int) / int_range

    seg_st = track.semitones[start_idx:end_idx].copy()
    valid = ~np.isnan(seg_st)
    if np.sum(valid) >= 4:
        xp = np.flatnonzero(valid)
        seg_st = np.interp(np.arange(length), xp, seg_st[valid])
        smooth_st = gaussian_filter1d(seg_st, sigma=1.5)
        vel = np.abs(np.gradient(smooth_st))
        sub_vel = vel[lo - start_idx : hi - start_idx]
        vel_score = sub_vel / (float(np.max(vel)) + 1e-6)
    else:
        vel_score = np.zeros(hi - lo)

    rel_pos = np.linspace((lo - start_idx) / length, (hi - start_idx) / length, hi - lo)
    pos_prior = np.exp(-0.5 * ((rel_pos - expected_ratio) / 0.18) ** 2)

    combined = 0.55 * valley_score + 0.20 * vel_score + 0.25 * pos_prior
    best_offset = int(np.argmax(combined))
    return lo + best_offset


def _default_islands(
    track: PitchTrack,
    syllables: list[SyllableSpec],
    islands: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    n_target = max(1, len(syllables))
    if n_target == 1:
        islands = _find_voiced_islands(
            track.voiced, track.time_step, merge_gap_ms=90.0, min_island_ms=35.0, intensity=track.intensity_db
        )
        best = max(
            islands,
            key=lambda isl: (isl[1] - isl[0]) * max(1.0, float(np.mean(track.intensity_db[isl[0] : isl[1]]) - 30.0)),
        )
        islands = [best]
    else:
        while len(islands) > n_target:
            durations = [(e - s) * track.time_step for s, e in islands]
            if durations[0] < 0.065 and durations[0] < 0.35 * max(durations):
                islands.pop(0)
                continue
            if durations[-1] < 0.065 and durations[-1] < 0.35 * max(durations):
                islands.pop(-1)
                continue

            gaps = [islands[i + 1][0] - islands[i][1] for i in range(len(islands) - 1)]
            min_gap_idx = int(np.argmin(gaps))
            merged_isl = (islands[min_gap_idx][0], islands[min_gap_idx + 1][1])
            islands = islands[:min_gap_idx] + [merged_isl] + islands[min_gap_idx + 2 :]

        if len(islands) == n_target and n_target == 2:
            d0 = (islands[0][1] - islands[0][0]) * track.time_step
            d1 = (islands[1][1] - islands[1][0]) * track.time_step
            if d0 < 0.055 and d1 > 0.30:
                islands = [islands[1]]
            elif d1 < 0.055 and d0 > 0.30 and syllables[1].spoken_tone != 5:
                islands = [islands[0]]

        while len(islands) < n_target:
            longest_idx = int(np.argmax([e - s for s, e in islands]))
            s, e = islands[longest_idx]

            expected_ratio = 0.50
            if n_target == 2 and len(islands) == 1:
                if syllables[1].spoken_tone == 5:
                    expected_ratio = 0.62
                elif syllables[0].spoken_tone == 3 and syllables[1].spoken_tone in (1, 2, 4):
                    expected_ratio = 0.46
            elif n_target - len(islands) >= 2:
                expected_ratio = 1.0 / (n_target - len(islands) + 1)

            split_idx = _choose_split_point(track, s, e, expected_ratio=expected_ratio)
            islands = islands[:longest_idx] + [(s, split_idx), (split_idx, e)] + islands[longest_idx + 1 :]
    return islands


MIN_VOICED_S = 0.03


def min_voiced_frames(time_step: float) -> int:
    return max(3, int(round(MIN_VOICED_S / time_step)))


def has_voiced_evidence(seg: SyllableSegment, time_step: float) -> bool:
    return seg.voiced_count >= min_voiced_frames(time_step)


ANCHOR_MIN_SYLLABLES = 5
ANCHOR_WINDOW_S = 0.09
ANCHOR_MIN_SEGMENT_S = 0.06
ANCHOR_MIN_VOICED_S = 0.025
ANCHOR_LEAD_S = 0.09


def _anchored_islands(
    track: PitchTrack,
    islands: list[tuple[int, int]],
    anchors: list[float],
) -> list[tuple[int, int]] | None:
    n = len(anchors)
    step = track.time_step
    t0 = float(track.times[0])
    min_frames = max(3, int(round(ANCHOR_MIN_SEGMENT_S / step)))
    min_voiced = max(3, int(round(ANCHOR_MIN_VOICED_S / step)))
    speech_start = islands[0][0]
    speech_end = islands[-1][1]
    if speech_end - speech_start < n * min_frames:
        return None

    idx = [int(round((a + ANCHOR_LEAD_S - t0) / step)) for a in anchors]
    slack = int(round(0.25 / step))
    if idx[0] < speech_start - slack or idx[-1] > speech_end + slack:
        return None

    half = max(5, int(round(ANCHOR_WINDOW_S / step)))
    bounds: list[int] = [speech_start]
    for k in range(1, n):
        lo_w = max(speech_start + min_frames, idx[k] - 2 * half)
        hi_w = min(speech_end - min_frames, idx[k] + 2 * half)
        if hi_w - lo_w < 10:
            return None
        ratio = float(np.clip((idx[k] - lo_w) / (hi_w - lo_w), 0.3, 0.7))
        cut = _choose_split_point(track, lo_w, hi_w, expected_ratio=ratio)
        cut = int(np.clip(cut, idx[k] - half, idx[k] + half))
        cut = max(cut, bounds[-1] + min_frames)
        bounds.append(cut)
    bounds.append(speech_end)
    if any(b - a < min_frames for a, b in zip(bounds, bounds[1:], strict=False)):
        return None

    spans: list[tuple[int, int]] = []
    for s, e in zip(bounds, bounds[1:], strict=False):
        voiced_idx = np.flatnonzero(track.voiced[s:e])
        if len(voiced_idx) < min_voiced:
            return None
        spans.append((s + int(voiced_idx[0]), s + int(voiced_idx[-1]) + 1))
    return spans


def _speech_islands(track: PitchTrack, count: int) -> list[tuple[int, int]]:
    islands = _find_voiced_islands(
        track.voiced, track.time_step, merge_gap_ms=35.0, min_island_ms=40.0, intensity=track.intensity_db
    )
    if len(islands) > count:
        energies = [float(np.mean(track.intensity_db[s:e])) for s, e in islands]
        max_e = max(energies)
        kept = [
            isl
            for isl, en in zip(islands, energies, strict=True)
            if en >= max_e - 15.0 or (isl[1] - isl[0]) * track.time_step >= 0.08
        ]
        if kept:
            islands = kept
    return islands


def _build_segments(track: PitchTrack, islands: list[tuple[int, int]], count: int) -> list[SyllableSegment]:
    segments: list[SyllableSegment] = []
    for idx, (s, e) in enumerate(islands[:count]):
        start_s = float(track.times[s])
        end_s = float(track.times[min(e - 1, len(track.times) - 1)]) + track.time_step
        v_count = int(np.sum(track.voiced[s:e]))
        mean_int = float(np.mean(track.intensity_db[s:e])) if e > s else 0.0
        segments.append(
            SyllableSegment(
                index=idx,
                start_idx=s,
                end_idx=e,
                start_s=start_s,
                end_s=end_s,
                duration_ms=round((end_s - start_s) * 1000.0, 1),
                mean_intensity_db=round(mean_int, 1),
                voiced_count=v_count,
            )
        )
    return segments


DP_LEAD_S = 0.07
DP_WINDOW_S = 0.12
DP_SIGMA_S = 0.06
DP_MIN_SEGMENT_S = 0.07
DP_EVIDENCE_WEIGHT = 3.0
DP_UNVOICED_PENALTY = 40.0


def _boundary_evidence(track: PitchTrack) -> np.ndarray:
    step = track.time_step
    smooth = gaussian_filter1d(track.intensity_db.astype(np.float64), sigma=2.0)
    size = max(3, int(round(0.24 / step)) | 1)
    local_max = maximum_filter1d(smooth, size=size, mode="nearest")
    local_min = minimum_filter1d(smooth, size=size, mode="nearest")
    valley = (local_max - smooth) / (local_max - local_min + 1.0)
    gap = gaussian_filter1d((~track.voiced).astype(np.float64), sigma=2.0)
    return 0.6 * valley + 0.4 * gap


def _dp_cuts(
    evidence: np.ndarray,
    start: int,
    end: int,
    expected: list[int],
    window: int,
    sigma: float,
    min_frames: int,
    voiced_cum: np.ndarray | None = None,
    min_voiced: int = 0,
) -> list[int] | None:
    def starved(a: int, b: int) -> float:
        if voiced_cum is None:
            return 0.0
        return DP_UNVOICED_PENALTY if int(voiced_cum[b] - voiced_cum[a]) < min_voiced else 0.0

    n_cuts = len(expected)
    if end - start < (n_cuts + 1) * min_frames:
        return None
    best: list[dict[int, tuple[float, int]]] = []
    prev: dict[int, tuple[float, int]] = {start: (0.0, start)}
    for k, center in enumerate(expected):
        lo = max(start + (k + 1) * min_frames, center - window)
        hi = min(end - (n_cuts - k) * min_frames, center + window)
        if lo > hi:
            lo = hi = int(np.clip(center, start + (k + 1) * min_frames, end - (n_cuts - k) * min_frames))
        cur: dict[int, tuple[float, int]] = {}
        for c in range(lo, hi + 1):
            local = DP_EVIDENCE_WEIGHT * float(evidence[min(c, len(evidence) - 1)]) - 0.5 * ((c - center) / sigma) ** 2
            options = [(score - starved(p, c), p) for p, (score, _) in prev.items() if c - p >= min_frames]
            if not options:
                continue
            score, p = max(options)
            cur[c] = (score + local, p)
        if not cur:
            return None
        best.append(cur)
        prev = cur
    final = {c: (score - starved(c, end), c) for c, (score, _) in prev.items() if end - c >= min_frames}
    if not final:
        return None
    cut = max(final, key=lambda c: final[c][0])
    cuts = [cut]
    for k in range(n_cuts - 1, 0, -1):
        cut = best[k][cut][1]
        cuts.append(cut)
    return cuts[::-1]


def segment_anchored(track: PitchTrack, count: int, anchors: list[float] | None) -> list[SyllableSegment] | None:
    if anchors is None or len(anchors) != count or count < ANCHOR_MIN_SYLLABLES:
        return None
    islands = _speech_islands(track, count)
    if not islands:
        return None
    step = track.time_step
    t0 = float(track.times[0])
    start, end = islands[0][0], islands[-1][1]
    expected = [int(round((a + DP_LEAD_S - t0) / step)) for a in anchors[1:]]
    if expected[0] < start - int(0.3 / step) or expected[-1] > end + int(0.3 / step):
        return None
    cuts = _dp_cuts(
        _boundary_evidence(track),
        start,
        end,
        expected,
        window=max(3, int(round(DP_WINDOW_S / step))),
        sigma=max(1.0, DP_SIGMA_S / step),
        min_frames=max(3, int(round(DP_MIN_SEGMENT_S / step))),
        voiced_cum=np.concatenate([[0], np.cumsum(track.voiced)]),
        min_voiced=min_voiced_frames(step),
    )
    if cuts is None:
        return None
    bounds = [start, *cuts, end]
    spans: list[tuple[int, int]] = []
    for s_idx, e_idx in zip(bounds, bounds[1:], strict=False):
        voiced_idx = np.flatnonzero(track.voiced[s_idx:e_idx])
        if len(voiced_idx) >= min_voiced_frames(step):
            spans.append((s_idx + int(voiced_idx[0]), s_idx + int(voiced_idx[-1]) + 1))
        else:
            spans.append((s_idx, e_idx))
    segments = _build_segments(track, spans, count)
    for seg, anchor in zip(segments, anchors, strict=True):
        seg.anchor_s = float(anchor)
    return segments


SHORT_ANCHOR_LEAD_S = DP_LEAD_S
SHORT_WINDOW_FRAC = 0.45
SHORT_SIGMA_FRAC = 0.25


def _main_island(track: PitchTrack) -> tuple[int, int]:
    wide = _find_voiced_islands(
        track.voiced, track.time_step, merge_gap_ms=90.0, min_island_ms=35.0, intensity=track.intensity_db
    )
    return max(wide, key=lambda isl: (isl[1] - isl[0]) * max(1.0, float(np.mean(track.intensity_db[isl[0] : isl[1]]) - 30.0)))


def _blind_cuts(track: PitchTrack, start: int, end: int, count: int) -> list[tuple[int, int]] | None:
    step = track.time_step
    length = end - start
    min_voiced = min_voiced_frames(step)
    cuts = _dp_cuts(
        _boundary_evidence(track),
        start,
        end,
        [int(start + length * k / count) for k in range(1, count)],
        window=max(3, int(length * SHORT_WINDOW_FRAC)),
        sigma=max(1.0, SHORT_SIGMA_FRAC * length / count),
        min_frames=max(3, int(round(DP_MIN_SEGMENT_S / step))),
        voiced_cum=np.concatenate([[0], np.cumsum(track.voiced)]),
        min_voiced=min_voiced,
    )
    if cuts is None:
        return None
    bounds = [start, *cuts, end]
    spans: list[tuple[int, int]] = []
    for s_idx, e_idx in zip(bounds, bounds[1:], strict=False):
        voiced_idx = np.flatnonzero(track.voiced[s_idx:e_idx])
        if len(voiced_idx) < min_voiced:
            return None
        spans.append((s_idx + int(voiced_idx[0]), s_idx + int(voiced_idx[-1]) + 1))
    return spans


def segment_short(track: PitchTrack, count: int) -> list[SyllableSegment] | None:
    if not 1 <= count < ANCHOR_MIN_SYLLABLES:
        return None
    islands = _speech_islands(track, count)
    if not islands:
        return None
    spans = [_main_island(track)] if count == 1 else _blind_cuts(track, islands[0][0], islands[-1][1], count)
    if spans is None:
        return None
    segments = _build_segments(track, spans, count)
    if not all(has_voiced_evidence(seg, track.time_step) for seg in segments):
        return None
    for seg in segments:
        seg.anchor_s = seg.start_s - SHORT_ANCHOR_LEAD_S
    return segments


def segment_syllables(
    track: PitchTrack,
    syllables: list[SyllableSpec],
    anchors: list[float] | None = None,
) -> list[SyllableSegment]:
    n_target = max(1, len(syllables))
    islands = _speech_islands(track, n_target)

    if not islands:
        return []

    anchored: list[tuple[int, int]] | None = None
    if anchors is not None and len(anchors) == len(syllables) >= ANCHOR_MIN_SYLLABLES:
        anchored = _anchored_islands(track, islands, anchors)
    if anchored is not None:
        islands = anchored
    else:
        islands = _default_islands(track, syllables, islands)

    return _build_segments(track, islands, n_target)
