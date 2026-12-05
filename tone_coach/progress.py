from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from fastapi import APIRouter

router = APIRouter()

TRACKED_TONES = (1, 2, 3, 4)
MIN_DAYS, MAX_DAYS = 7, 120
MIN_WEEKS, MAX_WEEKS = 4, 52


def _week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _bucket(start: date, scores: list[int], hits: dict[int, int], totals: dict[int, int]) -> dict[str, Any]:
    return {
        "start": start.isoformat(),
        "takes": len(scores),
        "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
        "tones": {
            str(t): {
                "accuracy": round(hits[t] / totals[t], 3) if totals[t] else None,
                "events": totals[t],
            }
            for t in TRACKED_TONES
        },
    }


def _buckets(
    starts: list[date],
    key: Callable[[date], date],
    attempts: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    scores: dict[date, list[int]] = defaultdict(list)
    hits: dict[date, dict[int, int]] = {s: dict.fromkeys(TRACKED_TONES, 0) for s in starts}
    totals: dict[date, dict[int, int]] = {s: dict.fromkeys(TRACKED_TONES, 0) for s in starts}
    for row in attempts:
        scores[key(datetime.fromisoformat(row["created_at"]).date())].append(int(row["overall_score"]))
    for row in events:
        tone = int(row["expected_tone"])
        bucket = key(datetime.fromisoformat(row["created_at"]).date())
        if tone not in TRACKED_TONES or bucket not in totals:
            continue
        totals[bucket][tone] += 1
        if row["detected_tone"] is not None and int(row["detected_tone"]) == tone:
            hits[bucket][tone] += 1
    return [_bucket(s, scores.get(s, []), hits[s], totals[s]) for s in starts]


def build_progress(
    history: dict[str, list[dict[str, Any]]],
    today: date,
    reviews: dict[str, Any],
    days: int = 30,
    weeks: int = 12,
) -> dict[str, Any]:
    days = max(MIN_DAYS, min(MAX_DAYS, days))
    weeks = max(MIN_WEEKS, min(MAX_WEEKS, weeks))
    attempts = history.get("attempts") or []
    events = history.get("events") or []
    day_starts = [today - timedelta(days=days - 1 - i) for i in range(days)]
    this_week = _week_start(today)
    week_starts = [this_week - timedelta(weeks=weeks - 1 - i) for i in range(weeks)]
    scores = [int(a["overall_score"]) for a in attempts]
    practised = {datetime.fromisoformat(a["created_at"]).date() for a in attempts}
    return {
        "today": today.isoformat(),
        "days": days,
        "weeks": weeks,
        "daily": _buckets(day_starts, lambda d: d, attempts, events),
        "weekly": _buckets(week_starts, _week_start, attempts, events),
        "totals": {
            "takes": len(scores),
            "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
            "days_practised": len(practised),
        },
        "reviews": reviews,
    }


def _storage() -> Any:
    from .server import get_storage

    return get_storage()


@router.get("/api/progress")
def get_progress(days: int = 30, weeks: int = 12) -> dict[str, Any]:
    history, reviews, today = _storage().progress_snapshot()
    return build_progress(history, today, reviews, days, weeks)
