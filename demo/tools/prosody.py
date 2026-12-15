from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
import parselmouth
from parselmouth.praat import call

from demo.tools import voices
from tone_coach.curriculum import DrillItem
from tone_coach.pitch import VoiceProfile
from tone_coach.reference import analyze_samples
from tone_coach.reference_quality import reference_issues

SEMITONES = {
    1: (4, 4.35, 4.25, 4.05, 3.8),
    2: (-1, -1.7, -0.6, 2.1, 4.8),
    3: (-0.8, -3.7, -5.2, -4, 1.8),
    4: (5, 4, 0.8, -3.8, -6),
    5: (-1, -1.4, -2, -2.6, -3.2),
}
HALF_THIRD = (-1, -3.5, -5, -5.1, -4.2)
NEUTRAL_AFTER_THIRD = (2.4, 2.4, 2, 1.5, 1.3)
DURATION_SECONDS = {1: 0.24, 2: 0.29, 3: 0.34, 4: 0.23, 5: 0.16}
READINGS = {
    "standard": {},
    "low": {2: (-2.6, -2.4, -0.7, 3.2, 5.1), 3: (-2, -4, -5.4, -5.3, -3.3), 5: (1, 0, -1, -1.8, -2.4)},
    "dipping": {2: (-2.8, -3.1, -1.5, 2.5, 4.8), 3: (-0.5, -4.6, -5.1, -2.8, 2.2), 5: (-1.6, -2, -2.6, -3.6, -4.4)},
    "descending": {3: (1.1, -1.7, -4.7, -5.7, -5.1), 4: (5, 4, 0, -3.9, -6)},
    "wide": {3: (-1, -3.6, -6.5, -6.8, -6.2), 2: (-1, -1.1, 0.2, 3.8, 5.6), 5: (-1, -2.2, -2.9, -3.9, -4.6)},
    "narrow": {3: (0.4, -3.6, -5.9, -5.6, -2.5), 4: (4.6, 3, -0.6, -4.2, -5.9), 2: (-1.6, -1.9, -0.2, 2.4, 4.4)},
    "measured": {
        2: (-1, -1, 0.8, 3.8, 5),
        3: (-2.6, -5.6, -7.2, -7.3, -5),
        4: (5, 5, 3.2, -1, -5.5),
        5: (1.4, 0.4, -0.8, -1.7, -2.4),
    },
    "emphatic": {
        2: (-3, -2.1, -0.2, 3.2, 5.4),
        3: (-0.2, -3.5, -6.8, -7.3, -6.8),
        4: (5.6, 4.8, 3, 0.1, -4.5),
        5: (-0.2, -1, -1.6, -2.8, -4.1),
    },
}


def resynthesize(samples: np.ndarray, sr: int, syllables: list[dict], center: float, reading: str) -> np.ndarray:
    sound = parselmouth.Sound(samples, sr)
    manipulation = call(sound, "To Manipulation", 0.01, center * 0.49, center * 1.95)
    pitch = call(manipulation, "Extract pitch tier")
    call(pitch, "Remove points between", 0, sound.duration)
    duration = call(manipulation, "Extract duration tier") if reading in ("measured", "emphatic") else None
    previous = None
    for index, syllable in enumerate(syllables):
        tone = syllable["expected_tone"]
        start = syllable["start_s"]
        length = syllable["end_s"] - start
        default = SEMITONES[tone]
        if tone == 3 and index < len(syllables) - 1:
            default = HALF_THIRD
        if tone == 5 and previous == 3:
            default = NEUTRAL_AFTER_THIRD
        offsets = READINGS[reading].get(tone, default)
        for position, offset in zip(np.linspace(0.05, 0.95, 5), offsets, strict=True):
            call(pitch, "Add point", start + position * length, center * 2 ** (offset / 12))
        if duration is not None:
            factor = min(1.6, max(0.72, DURATION_SECONDS[tone] / length))
            for position, scale in ((0.01, 1), (0.1, factor), (0.9, factor), (0.99, 1)):
                call(duration, "Add point", start + position * length, scale)
        previous = tone
    call([pitch, manipulation], "Replace pitch tier")
    if duration is not None:
        call([duration, manipulation], "Replace duration tier")
    audio = call(manipulation, "Get resynthesis (overlap-add)").values[0]
    return audio / max(1, np.max(np.abs(audio)) / 0.96)


def checked_take(mp3: bytes, item: DrillItem, profile: VoiceProfile) -> tuple[bytes, dict[str, Any], str] | None:
    samples, sr = voices.decode_reference(mp3)
    original = analyze_samples(samples, sr, item, profile, False)
    if not reference_issues(item.spoken_tones, original["syllables"]):
        return mp3, {key: original[key] for key in voices.REFERENCE_KEYS}, "original"
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "take.wav"
        for reading in READINGS:
            audio = resynthesize(samples, sr, original["syllables"], profile.f0_median_hz, reading)
            trial = analyze_samples(audio, sr, item, profile, False)
            if reference_issues(item.spoken_tones, trial["syllables"]):
                continue
            voices._write_wav(path, audio, sr)
            encoded = voices.encode_mp3(path)
            final = voices.analyse(encoded, item, profile)
            if not reference_issues(item.spoken_tones, final["syllables"]):
                return encoded, final, reading
    return None
