from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from .connected import MIN_CONNECTED_UNITS, abstain_threshold, connected_available, predict_posteriors
from .connected import candidate_scores as connected_candidate_scores
from .connected import confidence as connected_confidence
from .curriculum import DrillItem, SyllableSpec
from .neural import (
    neural_abstain_threshold,
    neural_available,
    predict_neural,
    predict_short,
    short_abstain_threshold,
    short_available,
    short_contour_inputs,
)
from .phonemes import Recognition, check_sounds
from .pitch import PitchTrack, VoiceProfile, map_semitones_to_chao
from .segmenter import SyllableSegment, has_voiced_evidence, segment_anchored, segment_short, segment_syllables


def get_target_curve(spoken_tone: int, tone_variant: str = "canonical", prev_tone: int | None = None) -> list[float]:
    t = np.linspace(0.0, 1.0, 20)
    if spoken_tone == 1:
        curve = np.full_like(t, 4.7)
    elif spoken_tone == 2:
        curve = 2.7 + 2.0 * (t ** 1.25)
    elif spoken_tone == 3:
        if tone_variant == "half3":
            curve = 2.4 - 1.2 * (t ** 0.8)
        else:
            fall = 2.4 - 1.3 * (np.minimum(t, 0.55) / 0.55)
            rise = 2.1 * (np.clip(t - 0.55, 0.0, None) / 0.45) ** 1.2
            curve = fall + rise
    elif spoken_tone == 4:
        curve = 4.9 - 3.7 * (t ** 0.95)
    else:
        if prev_tone == 3:
            curve = np.full_like(t, 3.3)
        elif prev_tone == 1:
            curve = np.full_like(t, 2.2)
        elif prev_tone == 2:
            curve = np.full_like(t, 2.5)
        else:
            curve = np.full_like(t, 1.7)
    return [round(float(v), 2) for v in curve]


NEUTRAL_ACCEPT_SCORE = 75.0
NEUTRAL_PRIOR = 3.0
NEUTRAL_PRIOR_AFTER = frozenset({2, 3})
JOINED_GAP_FRAMES = 8


@dataclass
class SyllableFeatures:
    start: float
    mid: float
    end: float
    min_val: float
    max_val: float
    mean_val: float
    delta: float
    slope1: float
    slope2: float
    min_pos: float
    max_pos: float
    dip_depth: float
    span: float
    head_max: float
    fall: float
    late_rise: float
    tail_slope: float
    tail_mean: float
    duration_ms: float
    rel_duration: float
    rel_intensity_db: float
    rel_mean_st: float


@dataclass
class ToneContext:
    n_syllables: int
    index: int
    calibrated: bool
    carryover: bool
    prev_tone: int | None
    prev: SyllableFeatures | None

    @property
    def is_final(self) -> bool:
        return self.index == self.n_syllables - 1

    @property
    def in_phrase(self) -> bool:
        return self.n_syllables >= 2


@dataclass
class SyllableResult:
    index: int
    hanzi: str
    pinyin_lexical: str
    pinyin_spoken: str
    lexical_tone: int
    expected_tone: int
    tone_variant: str
    detected_tone: int
    score: int
    status: str
    tone_scores: dict[str, int]
    sandhi_note: str | None
    feedback: str
    start_s: float
    end_s: float
    duration_ms: float
    contour_chao: list[float]
    target_chao: list[float]
    features: dict[str, float]
    sound: dict[str, Any] | None = None
    heard: bool = True
    unsure: bool = False
    best_guess: int = 0
    confidence: float | None = None


def _extract_syllable_contour(
    chao_track: np.ndarray,
    seg: SyllableSegment,
    trim_frac: float = 0.08,
    joined_trim_frac: float = 0.14,
    joined_before: bool = False,
    joined_after: bool = False,
) -> np.ndarray:
    raw = chao_track[seg.start_idx : seg.end_idx]
    valid = raw[~np.isnan(raw)]
    if len(valid) == 0:
        return np.array([], dtype=np.float64)

    if len(valid) >= 12:
        head = max(1, int(round(len(valid) * (joined_trim_frac if joined_before else trim_frac))))
        tail = max(1, int(round(len(valid) * (joined_trim_frac if joined_after else trim_frac))))
        trimmed = valid[head:-tail]
        if len(trimmed) >= 6:
            valid = trimmed
    return valid


def _compute_features(
    contour: np.ndarray,
    seg: SyllableSegment,
    utt_median_dur: float,
    utt_mean_int: float,
    syl_mean_st: float,
    utt_mean_st: float,
) -> tuple[SyllableFeatures, np.ndarray]:
    x_old = np.linspace(0.0, 1.0, len(contour))
    x_new = np.linspace(0.0, 1.0, 20)
    resampled = np.interp(x_new, x_old, contour)

    start = float(np.mean(resampled[:4]))
    mid = float(np.mean(resampled[8:12]))
    end = float(np.mean(resampled[-4:]))
    min_val = float(np.min(resampled))
    max_val = float(np.max(resampled))
    head_max = float(np.max(resampled[:9]))

    feats = SyllableFeatures(
        start=start,
        mid=mid,
        end=end,
        min_val=min_val,
        max_val=max_val,
        mean_val=float(np.mean(resampled)),
        delta=end - start,
        slope1=mid - start,
        slope2=end - mid,
        min_pos=float(np.argmin(resampled)) / 19.0,
        max_pos=float(np.argmax(resampled)) / 19.0,
        dip_depth=max(0.0, min(start, end) - min_val),
        span=max_val - min_val,
        head_max=head_max,
        fall=head_max - end,
        late_rise=end - float(np.min(resampled[:16])),
        tail_slope=end - float(np.mean(resampled[10:15])),
        tail_mean=float(np.mean(resampled[12:])),
        duration_ms=seg.duration_ms,
        rel_duration=seg.duration_ms / max(utt_median_dur, 1.0),
        rel_intensity_db=seg.mean_intensity_db - utt_mean_int,
        rel_mean_st=syl_mean_st - utt_mean_st,
    )
    return feats, resampled


def _over(value: float, limit: float, weight: float) -> float:
    return max(0.0, value - limit) * weight


def _under(value: float, limit: float, weight: float) -> float:
    return max(0.0, limit - value) * weight


def _score_t1(f: SyllableFeatures, ctx: ToneContext) -> float:
    fall_tolerance = 1.25 if ctx.is_final and ctx.in_phrase else (0.8 if ctx.is_final else 0.35)
    s = 100.0
    s -= _under(f.mean_val, 3.7, 34.0)
    s -= _over(f.delta, 1.0, 40.0)
    s -= _over(f.slope2, 0.45, 40.0)
    s -= _over(f.fall, fall_tolerance, 40.0)
    s -= _over(f.span, 1.4, 30.0)
    s -= _over(f.dip_depth, 0.4, 35.0)
    s -= _under(f.start, 3.3, 25.0)
    return s


def _score_t2(f: SyllableFeatures, ctx: ToneContext) -> float:
    s = 100.0
    if ctx.is_final:
        s -= _under(f.late_rise, 0.9, 50.0)
        s -= _under(f.end, 3.2, 25.0)
    else:
        s -= _under(max(f.late_rise, f.delta), 0.5 + float(np.clip((f.start - 3.0) * 0.6, 0.0, 0.5)), 50.0)
    s -= _under(f.tail_slope, -0.05, 60.0)
    s -= _over(f.min_pos, 0.8, 60.0)
    s -= _under(f.min_val, 1.2, 30.0)
    s -= _over(f.head_max - f.min_val, 1.3, 30.0)
    return s


def _score_t3(f: SyllableFeatures, ctx: ToneContext) -> float:
    full = 100.0 if ctx.is_final else 90.0
    full -= _over(f.min_val, 1.9, 40.0)
    if f.late_rise > 0.8:
        full -= _under(f.min_pos, 0.35, 60.0)
    full -= _over(f.tail_mean, 2.7, 25.0)
    full -= _under(f.min_pos, 0.15, 60.0)
    if ctx.carryover:
        full -= _over(f.min_val, 1.45, 40.0)
    else:
        full -= _over(f.start, 3.6, 25.0)

    half = 100.0 if not ctx.is_final else 90.0
    half -= _over(f.min_val, 2.0, 40.0)
    half -= _over(f.delta, 0.1, 45.0)
    half -= _over(f.mean_val, 2.7, 30.0)
    half -= _over(f.max_val, 3.6, 30.0)
    return max(full, half)


def _score_t4(f: SyllableFeatures, ctx: ToneContext) -> float:
    s = 100.0
    s -= _under(f.head_max, 4.0, 35.0)
    s -= _under(f.fall, 1.3 if ctx.is_final else 0.3, 50.0)
    if not ctx.is_final:
        s -= _under(f.head_max, 4.3, 30.0)
    s -= _over(f.max_pos, 0.5, 50.0)
    s -= _over(f.tail_slope, 0.15, 50.0)
    if ctx.is_final:
        s -= _under(f.min_val, 1.45, 35.0)
    return s


def _score_t5(f: SyllableFeatures, ctx: ToneContext) -> float:
    prev = ctx.prev
    if not ctx.in_phrase or ctx.index == 0 or prev is None:
        return 0.0
    s = 100.0
    s -= _over(f.rel_duration, 1.0, 50.0)
    s -= _over(f.rel_intensity_db, 2.0, 6.0)
    if ctx.prev_tone == 3:
        s -= _under(f.mean_val, prev.min_val + 0.6, 35.0)
        s -= _over(f.fall, 1.3, 35.0)
        return s
    s -= _over(f.late_rise, 0.6, 35.0)
    if ctx.prev_tone == 2:
        s -= _under(f.head_max, prev.end - 0.3, 30.0)
        s -= _under(f.min_val, 1.7, 35.0)
    elif ctx.prev_tone == 4:
        s -= _over(f.start, prev.end + 0.5, 40.0)
        s -= _over(f.mean_val, prev.mean_val - 0.4, 25.0)
    else:
        s -= _over(f.start, prev.end - 0.3, 30.0)
        s -= _over(f.mean_val, prev.mean_val - 0.6, 30.0)
    return s


def _score_tone_candidates(f: SyllableFeatures, ctx: ToneContext) -> dict[int, float]:
    raw = {
        1: _score_t1(f, ctx),
        2: _score_t2(f, ctx),
        3: _score_t3(f, ctx),
        4: _score_t4(f, ctx),
        5: _score_t5(f, ctx),
    }
    return {k: float(np.clip(v, 0.0, 100.0)) for k, v in raw.items()}


HEARD_AS: dict[int, str] = {
    1: "it stayed high and level, like Tone 1",
    2: "it rose, like Tone 2",
    3: "it dipped low, like Tone 3",
    4: "it fell, like Tone 4",
}

AIM_FOR: dict[str, str] = {
    "1": "keep it high and completely flat, like singing one sustained high note",
    "2": "start around mid-pitch and climb decisively to the top of your voice, like asking 'huh?'",
    "3": "drop all the way into the bottom of your voice (a gentle creak is fine), then let it lift",
    "half3": "use a Half-3rd: settle low and relaxed, no rise needed before the next syllable",
    "4": "launch from the top of your range and drop fast and sharply, like an emphatic 'No!'",
    "5": "make it quick, light and unstressed, about half a normal syllable",
}

POLISH: dict[str, str] = {
    "1": "hold it a little higher and steadier",
    "2": "make the rise bigger and finish higher",
    "3": "go lower at the bottom of the dip",
    "half3": "let it sit lower and stay relaxed",
    "4": "start higher and make the fall sharper",
    "5": "keep it shorter and lighter",
}


def _aim_key(spec: SyllableSpec) -> str:
    if spec.spoken_tone == 3 and spec.tone_variant == "half3":
        return "half3"
    return str(spec.spoken_tone)


def _shape_detail(tone: int, f: SyllableFeatures) -> str:
    if tone == 2 and f.end - f.start >= 0.3:
        return f" ({f.start:.1f} → {f.end:.1f})"
    if tone == 4 and f.head_max - f.end >= 0.3:
        return f" ({f.head_max:.1f} → {f.end:.1f})"
    if tone == 1 and f.span <= 1.0:
        return f" (around {f.mean_val:.1f}/5)"
    if tone == 3 and f.min_val <= 2.5:
        return f" (down to {f.min_val:.1f}/5)"
    return ""


def _generate_syllable_feedback(
    spec: SyllableSpec,
    detected: int,
    score: int,
    f: SyllableFeatures,
) -> str:
    exp = spec.spoken_tone
    syl_label = f"{spec.hanzi} ({spec.pinyin_spoken})" if spec.hanzi else spec.pinyin_spoken
    detail = _shape_detail(detected, f)

    if detected == exp:
        if score < 82:
            heard = "a neutral tone" if exp == 5 else f"Tone {exp}"
            return f"{syl_label}: heard as {heard}, but not quite clean; {POLISH[_aim_key(spec)]}."
        if spec.tone_variant == "half3":
            return f"Nice natural Half-3rd on {syl_label}: stayed low{detail} without an awkward bounce."
        if spec.tone_variant == "sandhi_t2":
            return f"Spot-on Tone Sandhi on {syl_label}! Clean rise{detail} instead of two low tones."
        if exp == 1:
            return f"Locked-in Tone 1 on {syl_label}: high and steady{detail}."
        if exp == 2:
            return f"Clean rising Tone 2 on {syl_label}{detail}."
        if exp == 3:
            return f"Solid low Tone 3 on {syl_label}{detail}."
        if exp == 4:
            return f"Crisp falling Tone 4 on {syl_label}{detail}."
        return f"Light, quick neutral tone on {syl_label} ({int(f.duration_ms)}ms)."

    if detected == 5:
        return (
            f"{syl_label}: too short and too weak, so it came out like a neutral tone; give it its full length "
            f"and voice, then the Tone {exp} shape."
        )
    if spec.sandhi_note and spec.tone_variant == "sandhi_t2" and detected == 3:
        return (
            f"Tone Sandhi trap on {syl_label}: it's written as Tone 3, but before another Tone 3 "
            f"you must pronounce it as a rising Tone 2 ({spec.pinyin_spoken}). Yours stayed low like Tone 3."
        )
    if exp == 5:
        return f"{syl_label}: {HEARD_AS[detected]}{detail}, with a full tone shape; {AIM_FOR['5']}."
    return f"{syl_label}: {HEARD_AS[detected]}{detail}; {AIM_FOR[_aim_key(spec)]}."


@dataclass
class SyllableContours:
    full_chao: np.ndarray
    feats: list[SyllableFeatures]
    resampled: list[np.ndarray]
    joined_before: list[bool]


def syllable_contours(
    track: PitchTrack, segments: list[SyllableSegment], profile: VoiceProfile | None
) -> SyllableContours:
    active_st = track.semitones[segments[0].start_idx : segments[-1].end_idx]
    _, st_low, st_high = map_semitones_to_chao(active_st, profile=profile)
    span = max(4.5, st_high - st_low)
    full_chao = np.where(
        np.isnan(track.semitones),
        np.nan,
        np.clip(1.0 + 4.0 * (track.semitones - st_low) / span, -1.0, 7.0),
    )
    valid_st = active_st[~np.isnan(active_st)]
    utt_mean_st = float(np.mean(valid_st)) if len(valid_st) > 0 else 0.0
    utt_median_dur = float(np.median([s.duration_ms for s in segments]))
    utt_mean_int = float(np.mean([s.mean_intensity_db for s in segments]))
    out = SyllableContours(full_chao, [], [], [])
    for idx, seg in enumerate(segments):
        joined_before = idx > 0 and seg.start_idx - segments[idx - 1].end_idx <= JOINED_GAP_FRAMES
        joined_after = idx + 1 < len(segments) and segments[idx + 1].start_idx - seg.end_idx <= JOINED_GAP_FRAMES
        contour = _extract_syllable_contour(full_chao, seg, joined_before=joined_before, joined_after=joined_after)
        if len(contour) < 3:
            contour = np.array([3.0, 3.0, 3.0], dtype=np.float64)
        seg_st = track.semitones[seg.start_idx : seg.end_idx]
        seg_st_valid = seg_st[~np.isnan(seg_st)]
        syl_mean_st = float(np.mean(seg_st_valid)) if len(seg_st_valid) > 0 else utt_mean_st
        feats, resampled = _compute_features(
            contour=contour,
            seg=seg,
            utt_median_dur=utt_median_dur,
            utt_mean_int=utt_mean_int,
            syl_mean_st=syl_mean_st,
            utt_mean_st=utt_mean_st,
        )
        out.feats.append(feats)
        out.resampled.append(resampled)
        out.joined_before.append(joined_before)
    return out


def blind_tone_scores(track: PitchTrack, segments: list[SyllableSegment], profile: VoiceProfile | None) -> np.ndarray:
    contours = syllable_contours(track, segments, profile)
    calibrated = bool(profile and profile.calibrated)
    out = np.zeros((len(segments), 5))
    prev_tone: int | None = None
    prev_feats: SyllableFeatures | None = None
    for idx, seg in enumerate(segments):
        feats = contours.feats[idx]
        ctx = ToneContext(len(segments), idx, calibrated, contours.joined_before[idx], prev_tone, prev_feats)
        scores = _score_tone_candidates(feats, ctx)
        out[idx] = [scores[t] / 100.0 for t in range(1, 6)]
        heard = has_voiced_evidence(seg, track.time_step)
        prev_tone = int(np.argmax(out[idx])) + 1 if heard else None
        prev_feats = feats if heard else None
    return out


def active_abstain_threshold() -> float:
    return neural_abstain_threshold() if neural_available() else abstain_threshold()


def _active_posteriors(track: PitchTrack, segments: list[SyllableSegment], profile: VoiceProfile | None) -> np.ndarray:
    if neural_available():
        return predict_neural(track, segments, profile)
    return predict_posteriors(track, segments, profile)


def _expect_neutral(post: np.ndarray) -> np.ndarray:
    boosted = np.array(post, dtype=np.float64)
    boosted[4] *= NEUTRAL_PRIOR
    return boosted / boosted.sum()


def recognize_tones(
    track: PitchTrack, count: int, profile: VoiceProfile | None, anchors: list[float] | None
) -> tuple[list[SyllableSegment], np.ndarray, float] | None:
    if count < MIN_CONNECTED_UNITS:
        segments = segment_short(track, count) if short_available() else None
        if segments is None:
            return None
        contour = blind_tone_scores(track, segments, profile) if short_contour_inputs() else None
        return segments, predict_short(track, segments, profile, contour), short_abstain_threshold()
    if not (neural_available() or connected_available()):
        return None
    segments = segment_anchored(track, count, anchors)
    if segments is None:
        return None
    return segments, _active_posteriors(track, segments, profile), active_abstain_threshold()


def analyze_utterance(
    track: PitchTrack,
    item: DrillItem,
    profile: VoiceProfile | None = None,
    recognition: Recognition | None = None,
) -> dict[str, Any]:
    report = check_sounds(item, recognition)
    recognized = recognize_tones(track, len(item.syllables), profile, report.anchors)
    posteriors: np.ndarray | None = None
    unsure_below = 0.0
    if recognized is not None:
        segments, posteriors, unsure_below = recognized
    else:
        segments = segment_syllables(track, item.syllables, report.anchors)
    if not segments:
        raise ValueError("No clear voice detected in the recording. Check your mic and speak clearly.")

    contours = syllable_contours(track, segments, profile)
    speech_start = segments[0].start_idx
    speech_end = segments[-1].end_idx
    full_chao = contours.full_chao

    n_syl = len(item.syllables)
    calibrated = bool(profile and profile.calibrated)

    syl_results: list[SyllableResult] = []
    prev_feats: SyllableFeatures | None = None
    for idx, (spec, seg) in enumerate(zip(item.syllables, segments, strict=False)):
        feats, resampled = contours.feats[idx], contours.resampled[idx]
        prev_tone = item.syllables[idx - 1].spoken_tone if idx > 0 else None
        ctx = ToneContext(
            n_syllables=n_syl,
            index=idx,
            calibrated=calibrated,
            carryover=contours.joined_before[idx],
            prev_tone=syl_results[-1].detected_tone if syl_results else None,
            prev=prev_feats,
        )
        heard = has_voiced_evidence(seg, track.time_step)
        prev_feats = feats if heard else None

        conf: float | None = None
        raw_guess: int | None = None
        if posteriors is not None:
            probs = posteriors[idx]
            raw_guess = int(np.argmax(probs)) + 1
            conf = float(connected_confidence(probs))
            if n_syl < MIN_CONNECTED_UNITS and spec.spoken_tone == 5 and prev_tone in NEUTRAL_PRIOR_AFTER:
                probs = _expect_neutral(probs)
            cand_scores = dict(zip(range(1, 6), connected_candidate_scores(probs).tolist(), strict=True))
            active_tones = [1, 2, 3, 4, 5]
            detected = int(np.argmax(probs)) + 1
        else:
            cand_scores = _score_tone_candidates(feats, ctx)
            active_tones = [1, 2, 3, 4, 5] if spec.spoken_tone == 5 else [1, 2, 3, 4]
            detected = max(active_tones, key=lambda t: cand_scores[t])
            if spec.spoken_tone == 5 and cand_scores[5] >= NEUTRAL_ACCEPT_SCORE:
                detected = 5

        if not heard:
            detected = 0
            cand_scores = dict.fromkeys(range(1, 6), 0.0)
        best_guess = raw_guess if heard and raw_guess is not None else detected
        unsure = heard and conf is not None and conf < unsure_below

        exp_score = cand_scores[spec.spoken_tone]
        best_other = max(cand_scores[t] for t in active_tones if t != spec.spoken_tone)
        if detected == 5 == spec.spoken_tone:
            best_other = min(best_other, exp_score)

        if best_other > exp_score:
            margin = best_other - exp_score
            final_score = max(0.0, exp_score - 0.65 * margin)
        else:
            final_score = min(100.0, exp_score + min(4.0, (exp_score - best_other) * 0.12))

        score_int = int(round(final_score))
        if score_int >= 80 and detected == spec.spoken_tone:
            status = "great"
        elif score_int >= 62:
            status = "close"
        else:
            status = "off"

        label = f"{spec.hanzi} ({spec.pinyin_spoken})" if spec.hanzi else spec.pinyin_spoken
        if unsure:
            detected = 0
            status = "unsure"
            feedback = f"{label}: couldn't tell which tone that was; try it a bit slower, with a clear pitch shape."
        elif heard:
            feedback = _generate_syllable_feedback(spec, detected, score_int, feats)
        else:
            feedback = f"{label}: no clear voice was heard on this syllable; say it out loud and keep your voice on through it."
        target_curve = get_target_curve(spec.spoken_tone, spec.tone_variant, prev_tone=prev_tone)

        syl_results.append(
            SyllableResult(
                index=idx,
                hanzi=spec.hanzi,
                pinyin_lexical=spec.pinyin_lexical,
                pinyin_spoken=spec.pinyin_spoken,
                lexical_tone=spec.lexical_tone,
                expected_tone=spec.spoken_tone,
                tone_variant=spec.tone_variant,
                detected_tone=detected,
                score=score_int,
                status=status,
                tone_scores={str(k): int(round(cand_scores[k])) for k in active_tones if k != 5 or 5 in (detected, spec.spoken_tone)},
                sandhi_note=spec.sandhi_note,
                feedback=feedback,
                start_s=round(seg.start_s, 3),
                end_s=round(seg.end_s, 3),
                duration_ms=seg.duration_ms,
                contour_chao=[round(float(np.clip(v, 0.2, 5.8)), 2) for v in resampled],
                target_chao=target_curve,
                features={
                    "start": round(feats.start, 2),
                    "mid": round(feats.mid, 2),
                    "end": round(feats.end, 2),
                    "min": round(feats.min_val, 2),
                    "max": round(feats.max_val, 2),
                    "delta": round(feats.delta, 2),
                    "duration_ms": round(feats.duration_ms, 0),
                },
                sound=report.syllables[idx] if report.available and idx < len(report.syllables) else None,
                heard=heard,
                unsure=unsure,
                best_guess=best_guess,
                confidence=round(conf, 3) if conf is not None else None,
            )
        )

    sure = [r for r in syl_results if not r.unsure]
    scored = sure or syl_results
    overall_score = int(round(float(np.mean([r.score for r in scored]))))
    all_matched = bool(sure) and all(r.detected_tone == r.expected_tone for r in sure)

    if overall_score >= 85 and all_matched:
        summary = "Nailed it! Every tone contour hit its target cleanly."
    elif overall_score >= 72:
        weakest = min(scored, key=lambda r: r.score)
        summary = f"Close! Focus on syllable {weakest.index + 1} ({weakest.pinyin_spoken}): {weakest.feedback}"
    else:
        weakest = min(scored, key=lambda r: r.score)
        summary = f"Needs another pass—{weakest.feedback}"

    sound_summary = report.summary
    if report.available and report.detail and report.summary and all_matched and overall_score >= 72:
        sound_summary = f"Tones matched, but the sounds didn't match {report.detail}."

    t0 = segments[0].start_s
    t1 = segments[-1].end_s
    span_t = max(t1 - t0, 0.05)
    raw_points = []
    for i in range(speech_start, speech_end):
        val = full_chao[i]
        raw_points.append(
            {
                "t": round((float(track.times[i]) - t0) / span_t, 4),
                "chao": None if np.isnan(val) else round(float(np.clip(val, 0.2, 5.8)), 2),
                "hz": None if track.f0_hz[i] <= 0 else round(float(track.f0_hz[i]), 1),
            }
        )

    return {
        "item_id": item.id,
        "hanzi": item.hanzi,
        "english": item.english,
        "overall_score": overall_score,
        "all_tones_matched": all_matched,
        "summary": summary,
        "sandhi_notes": item.sandhi_notes,
        "calibrated": calibrated,
        "speech_duration_ms": round(span_t * 1000.0, 1),
        "phoneme_available": report.available,
        "heard_text": report.heard_text,
        "sound_score": report.sound_score,
        "sound_summary": sound_summary,
        "syllables": [asdict(r) for r in syl_results],
        "contour_points": raw_points,
        "syllable_spans_norm": [
            {
                "start": round((s.start_s - t0) / span_t, 4),
                "end": round((s.end_s - t0) / span_t, 4),
            }
            for s in segments
        ],
    }
