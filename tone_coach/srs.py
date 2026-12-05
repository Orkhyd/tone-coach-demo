from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

START_EASE = 2.5
MIN_EASE = 1.3
QUALITY_FLOORS = ((90, 5), (80, 4), (62, 3), (45, 2), (25, 1))
MAX_INTERVAL_DAYS = 180


@dataclass(frozen=True)
class ReviewState:
    item_id: str
    reps: int
    interval_days: int
    ease: float
    lapses: int
    last_review: date
    due: date


def quality(score: float) -> int:
    for floor, value in QUALITY_FLOORS:
        if score >= floor:
            return value
    return 0


def _due(day: date, interval: int) -> date:
    try:
        return day + timedelta(days=interval)
    except OverflowError:
        return date.max


def _step(state: ReviewState | None, item_id: str, q: int, day: date) -> ReviewState:
    reps = state.reps if state else 0
    interval = state.interval_days if state else 0
    ease = state.ease if state else START_EASE
    lapses = state.lapses if state else 0
    if q < 3:
        reps = 0
        interval = 1
        lapses += 1
    else:
        reps += 1
        if reps == 1:
            interval = 1
        elif reps == 2:
            interval = 3
        else:
            interval = round(interval * ease)
        interval = min(interval, MAX_INTERVAL_DAYS)
    gap = 5 - q
    ease = max(MIN_EASE, ease + 0.1 - gap * (0.08 + gap * 0.02))
    return ReviewState(item_id, reps, interval, round(ease, 4), lapses, day, _due(day, interval))


def schedule(rows: Iterable[tuple[str, float, datetime]]) -> dict[str, ReviewState]:
    ordered = sorted(rows, key=lambda row: row[2])
    states: dict[str, ReviewState] = {}
    seen: set[tuple[str, date]] = set()
    for item_id, score, created_at in ordered:
        day = created_at.date()
        if (item_id, day) in seen:
            continue
        seen.add((item_id, day))
        current = states.get(item_id)
        q = quality(score)
        if current is not None and q >= 3 and day < current.due:
            continue
        states[item_id] = _step(current, item_id, q, day)
    return states


def due_item_ids(states: dict[str, ReviewState], today: date) -> list[str]:
    due = [s for s in states.values() if s.due <= today]
    due.sort(key=lambda s: (s.due, s.ease, s.item_id))
    return [s.item_id for s in due]


def reviews_summary(states: dict[str, ReviewState], today: date) -> dict[str, Any]:
    due_ids = due_item_ids(states, today)
    upcoming = [s.due for s in states.values() if s.due > today]
    return {
        "due_today": len(due_ids),
        "due_item_ids": due_ids,
        "scheduled": len(states),
        "next_due": min(upcoming).isoformat() if upcoming else None,
    }
