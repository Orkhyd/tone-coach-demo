from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import parselmouth
from scipy.ndimage import median_filter


def hz_to_semitones(hz: np.ndarray | float, ref_hz: float = 100.0) -> np.ndarray | float:
    return 12.0 * np.log2(np.maximum(hz, 1e-6) / ref_hz)


def semitones_to_hz(st: float, ref_hz: float = 100.0) -> float:
    return float(ref_hz * (2.0 ** (st / 12.0)))


MIN_CALIBRATED_SPAN_ST = 9.0


@dataclass
class VoiceProfile:
    f0_low_hz: float = 110.0
    f0_high_hz: float = 260.0
    f0_median_hz: float = 175.0
    calibrated: bool = False

    @property
    def st_low(self) -> float:
        return float(hz_to_semitones(self.f0_low_hz))

    @property
    def st_high(self) -> float:
        return float(hz_to_semitones(self.f0_high_hz))

    @property
    def st_span(self) -> float:
        return max(4.0, self.st_high - self.st_low)

    def to_dict(self) -> dict:
        return {
            "f0_low_hz": round(self.f0_low_hz, 1),
            "f0_high_hz": round(self.f0_high_hz, 1),
            "f0_median_hz": round(self.f0_median_hz, 1),
            "semitone_span": round(self.st_span, 1),
            "calibrated": self.calibrated,
        }


@dataclass
class PitchTrack:
    times: np.ndarray
    f0_hz: np.ndarray
    semitones: np.ndarray
    intensity_db: np.ndarray
    voiced: np.ndarray
    duration: float
    time_step: float = 0.005


def _fix_octave_jumps(st: np.ndarray, jump_st: float = 8.0, window: int = 6) -> np.ndarray:
    out = st.copy()
    anchor = int(np.argmin(np.abs(out - np.median(out))))
    for order in (range(anchor + 1, len(out)), range(anchor - 1, -1, -1)):
        accepted = [float(out[anchor])]
        for idx in order:
            ref = float(np.median(accepted[-window:]))
            diff = float(out[idx]) - ref
            if abs(diff) > jump_st:
                folded = float(out[idx]) - 12.0 * round(diff / 12.0)
                if abs(folded - ref) > 4.0:
                    out[idx] = np.nan
                    continue
                out[idx] = folded
            accepted.append(float(out[idx]))
    return out


def _clean_voiced_islands(
    f0_hz: np.ndarray,
    min_island_frames: int = 4,
    median_kernel: int = 5,
) -> np.ndarray:
    cleaned = f0_hz.copy()
    n = len(cleaned)
    i = 0
    while i < n:
        if cleaned[i] <= 0:
            i += 1
            continue
        j = i
        while j < n and cleaned[j] > 0:
            j += 1
        island_len = j - i
        if island_len < min_island_frames:
            cleaned[i:j] = 0.0
            i = j
            continue
        st = _fix_octave_jumps(np.asarray(hz_to_semitones(cleaned[i:j]), dtype=np.float64))
        keep = ~np.isnan(st)
        st = np.interp(np.arange(island_len), np.flatnonzero(keep), st[keep])
        k = min(median_kernel, island_len if island_len % 2 == 1 else max(1, island_len - 1))
        if k >= 3:
            med = median_filter(st, size=k, mode="nearest")
            outlier = np.abs(st - med) > 5.5
            st[outlier] = med[outlier]
            st = median_filter(st, size=3, mode="nearest")
        cleaned[i:j] = np.where(keep, 100.0 * (2.0 ** (st / 12.0)), 0.0)
        i = j
    return cleaned


def extract_pitch_track(
    samples: np.ndarray,
    sr: int,
    profile: VoiceProfile | None = None,
    time_step: float = 0.005,
) -> PitchTrack:
    if len(samples) == 0:
        empty = np.array([], dtype=np.float64)
        return PitchTrack(empty, empty, empty, empty, np.array([], dtype=bool), 0.0, time_step)

    peak = float(np.max(np.abs(samples)))
    if peak > 1e-5:
        samples = (samples / peak) * 0.9

    sound = parselmouth.Sound(samples.astype(np.float64), sampling_frequency=float(sr))
    duration = float(sound.get_total_duration())

    if profile and profile.calibrated:
        pitch_floor = max(55.0, profile.f0_low_hz * 0.65)
        pitch_ceiling = min(550.0, profile.f0_high_hz * 1.45)
    else:
        pitch_floor = 65.0
        pitch_ceiling = 480.0

    pitch = sound.to_pitch_ac(
        time_step=time_step,
        pitch_floor=pitch_floor,
        max_number_of_candidates=15,
        very_accurate=True,
        silence_threshold=0.03,
        voicing_threshold=0.37,
        octave_cost=0.015,
        octave_jump_cost=0.40,
        voiced_unvoiced_cost=0.11,
        pitch_ceiling=pitch_ceiling,
    )

    intensity = sound.to_intensity(minimum_pitch=max(75.0, pitch_floor), time_step=time_step)

    times = pitch.xs()
    f0_raw = np.array([pitch.get_value_at_time(float(t)) for t in times], dtype=np.float64)
    f0_raw = np.where(np.isnan(f0_raw), 0.0, f0_raw)

    voiced_vals = f0_raw[f0_raw > 0]
    if len(voiced_vals) >= 10:
        med_st = float(np.median(hz_to_semitones(voiced_vals)))
        all_st = np.where(f0_raw > 0, hz_to_semitones(np.maximum(f0_raw, 1.0)), np.nan)
        bad = (f0_raw > 0) & ((all_st < med_st - 15.0) | (all_st > med_st + 13.0))
        f0_raw[bad] = 0.0

    f0_clean = _clean_voiced_islands(f0_raw, min_island_frames=4, median_kernel=5)

    int_vals = np.array([intensity.get_value(float(t)) for t in times], dtype=np.float64)
    if np.all(np.isnan(int_vals)):
        int_vals = np.zeros_like(times)
    else:
        min_int = float(np.nanmin(int_vals))
        int_vals = np.where(np.isnan(int_vals), min_int, int_vals)

    if len(int_vals) > 0:
        max_int = float(np.percentile(int_vals, 98))
        quiet_mask = int_vals < (max_int - 24.0)
        f0_clean[quiet_mask] = 0.0

    voiced = f0_clean > 0
    semitones = np.where(voiced, hz_to_semitones(np.maximum(f0_clean, 1.0)), np.nan)

    return PitchTrack(
        times=times,
        f0_hz=f0_clean,
        semitones=semitones,
        intensity_db=int_vals,
        voiced=voiced,
        duration=duration,
        time_step=time_step,
    )


def calibrate_voice_from_audio(samples: np.ndarray, sr: int) -> VoiceProfile:
    track = extract_pitch_track(samples, sr, profile=None)
    voiced_st = track.semitones[track.voiced]
    if len(voiced_st) < 20:
        raise ValueError("Not enough voiced speech detected. Speak clearly for 2-4 seconds from low to high.")

    p05 = float(np.percentile(voiced_st, 5))
    p50 = float(np.percentile(voiced_st, 50))
    p95 = float(np.percentile(voiced_st, 95))

    span = p95 - p05
    if span < MIN_CALIBRATED_SPAN_ST:
        pad = MIN_CALIBRATED_SPAN_ST - span
        p05 -= pad * 0.65
        p95 += pad * 0.35
    elif span > 16.0:
        p05 = float(np.percentile(voiced_st, 8))
        p95 = float(np.percentile(voiced_st, 92))
        if p95 - p05 > 16.0:
            mid = (p05 + p95) / 2.0
            p05 = mid - 8.0
            p95 = mid + 8.0

    return VoiceProfile(
        f0_low_hz=semitones_to_hz(p05),
        f0_high_hz=semitones_to_hz(p95),
        f0_median_hz=semitones_to_hz(p50),
        calibrated=True,
    )


def register_adapted_range(
    valid_st: np.ndarray,
    profile: VoiceProfile,
    follow: float = 0.8,
    max_shift_st: float = 7.0,
    movement_ratio: float = 0.45,
) -> tuple[float, float]:
    span = profile.st_span
    st_low = profile.st_low
    st_high = st_low + span
    if len(valid_st) < 10:
        return st_low, st_high
    top = float(np.percentile(valid_st, 95))
    movement = float(np.percentile(valid_st, 90) - np.percentile(valid_st, 10))
    if movement < movement_ratio * span:
        return st_low, st_high
    span = max(span, movement / 0.9)
    shift = follow * float(np.clip(top - (st_high - 0.05 * span), -max_shift_st, max_shift_st))
    return st_high + shift - span, st_high + shift


def map_semitones_to_chao(
    semitones: np.ndarray,
    profile: VoiceProfile | None = None,
) -> tuple[np.ndarray, float, float]:
    valid = semitones[~np.isnan(semitones)]
    if len(valid) == 0:
        return np.full_like(semitones, np.nan), 0.0, 10.0

    if profile and profile.calibrated:
        st_low, st_high = register_adapted_range(valid, profile)
    else:
        p05 = float(np.percentile(valid, 5))
        p95 = float(np.percentile(valid, 95))
        p50 = float(np.percentile(valid, 50))
        observed_span = p95 - p05
        if observed_span >= 7.5:
            st_low = p05 - 0.4
            st_high = p95 + 0.4
        else:
            half_span = 4.5
            st_low = p50 - half_span
            st_high = p50 + half_span

    span = max(4.5, st_high - st_low)
    chao = 1.0 + 4.0 * (semitones - st_low) / span
    chao = np.where(np.isnan(chao), np.nan, np.clip(chao, 0.2, 5.8))
    return chao, st_low, st_high
