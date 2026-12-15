from __future__ import annotations

from collections.abc import Sequence
from math import isfinite
from statistics import median
from typing import Any

DRILL_CATEGORIES = ("single", "pair", "sandhi", "duel")


def _issue(tone: int, syllable: dict[str, Any]) -> str | None:
    if syllable.get("expected_tone") != tone:
        return "stale target"
    if not syllable.get("heard") or syllable.get("unsure"):
        return "uncertain"
    if syllable.get("detected_tone") != tone:
        return "tone mismatch"
    contour = syllable.get("contour_chao") or []
    if len(contour) < 5 or not all(isinstance(point, (int, float)) and isfinite(point) for point in contour):
        return "missing pitch"
    third = len(contour) // 3
    drift = median(contour[-third:]) - median(contour[:third])
    if tone == 1:
        if abs(drift) > 1.15:
            return "first-tone drift"
        if median(contour) - median(contour[-3:]) > 1.2:
            return "first-tone tail drop"
        if median(contour) < 3.25:
            return "low first tone"
    if (tone == 2 and drift < -0.75) or (tone == 4 and drift > 0.75):
        return "opposite direction"
    return None


def reference_issues(tones: Sequence[int], syllables: Sequence[dict[str, Any]]) -> dict[int, str]:
    if len(tones) != len(syllables) or not tones:
        return {-1: "syllable count"}
    return {i: issue for i, tone in enumerate(tones) if (issue := _issue(tone, syllables[i]))}


def screened_points(data: dict[str, Any], issues: dict[int, str]) -> list[dict[str, Any]]:
    points = data["contour_points"]
    if not issues:
        return points
    clear = [span for i, span in enumerate(data["syllable_spans_norm"]) if i not in issues and -1 not in issues]
    return [
        point if any(s["start"] <= point["t"] < s["end"] for s in clear) else {**point, "chao": None, "hz": None}
        for point in points
    ]
