from __future__ import annotations

import json
import math
import os
import sqlite3
import threading
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .curriculum import CURRICULUM_BY_ID, DrillItem
from .pitch import hz_to_semitones
from .reference import ROOT_DIR
from .srs import reviews_summary, schedule

TONES = (1, 2, 3, 4, 5)
F0_MIN_HZ = 40.0
F0_MAX_HZ = 1000.0
EMA_KEEP = 0.4
EMA_NEW = 0.6
DRIFT_WINDOW = 5
DRIFT_THRESHOLD_ST = 2.5
INSIGHT_MIN_COUNT = 3
INSIGHT_MIN_RATE = 0.15
INSIGHT_LIMIT = 3
CUSTOM_ITEM_ID = "custom"

SCHEMA = """
CREATE TABLE IF NOT EXISTS voice_profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    f0_low_hz REAL NOT NULL,
    f0_high_hz REAL NOT NULL,
    f0_median_hz REAL NOT NULL,
    semitone_span REAL NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id TEXT NOT NULL,
    pair_key TEXT,
    overall_score INTEGER NOT NULL,
    all_matched INTEGER NOT NULL,
    utterance_median_st REAL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_attempts_item ON attempts(item_id);
CREATE TABLE IF NOT EXISTS syllable_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id INTEGER NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
    expected_tone INTEGER NOT NULL,
    detected_tone INTEGER,
    position TEXT NOT NULL,
    score REAL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS saved_custom (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pinyin TEXT NOT NULL,
    hanzi TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kv_prefs (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mastery_baseline (
    item_id TEXT PRIMARY KEY,
    ema INTEGER NOT NULL,
    best INTEGER NOT NULL,
    last INTEGER NOT NULL,
    attempts INTEGER NOT NULL,
    imported_at TEXT NOT NULL
);
"""


def default_db_path() -> Path:
    return Path(os.environ.get("TONE_COACH_DB_PATH", str(ROOT_DIR / ".cache" / "tone_coach.db")))


def _local_now() -> datetime:
    return datetime.now().astimezone()


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _valid_range(low: Any, high: Any) -> tuple[float, float] | None:
    low_f = _finite(low)
    high_f = _finite(high)
    if low_f is None or high_f is None:
        return None
    if not (F0_MIN_HZ <= low_f < high_f <= F0_MAX_HZ):
        return None
    return low_f, high_f


def _position(index: int, count: int) -> str:
    if count == 1:
        return "single"
    if index == 0:
        return "initial"
    if index == count - 1:
        return "final"
    return "medial"


def _tone_or_none(value: Any) -> int | None:
    number = _finite(value)
    if number is None or int(number) != number or int(number) not in TONES:
        return None
    return int(number)


def _empty_entry_state() -> dict[str, Any]:
    return {"ema": None, "best": 0, "last": 0, "attempts": 0, "last_at": None}


def _fold(baseline: sqlite3.Row | None, attempts: list[tuple[int, str]]) -> dict[str, Any] | None:
    entry = _empty_entry_state()
    if baseline is not None:
        entry.update(
            ema=int(baseline["ema"]),
            best=int(baseline["best"]),
            last=int(baseline["last"]),
            attempts=int(baseline["attempts"]),
        )
    for score, created_at in attempts:
        prev = entry["ema"]
        entry["ema"] = score if prev is None else round(prev * EMA_KEEP + score * EMA_NEW)
        entry["best"] = max(entry["best"], score)
        entry["last"] = score
        entry["attempts"] += 1
        entry["last_at"] = created_at
    if entry["attempts"] == 0 or entry["ema"] is None:
        return None
    return entry


def _after_baseline(rows: list[sqlite3.Row], baseline: sqlite3.Row | None) -> list[tuple[int, str]]:
    cutoff = datetime.fromisoformat(baseline["imported_at"]) if baseline is not None else None
    kept: list[tuple[int, str]] = []
    for row in rows:
        if cutoff is not None and datetime.fromisoformat(row["created_at"]) <= cutoff:
            continue
        kept.append((int(row["overall_score"]), row["created_at"]))
    return kept


def _profile_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "f0_low_hz": row["f0_low_hz"],
        "f0_high_hz": row["f0_high_hz"],
        "f0_median_hz": row["f0_median_hz"],
        "semitone_span": row["semitone_span"],
        "calibrated": True,
        "updated_at": row["updated_at"],
    }


class Storage:
    def __init__(self, path: Path | str | None = None, now: Callable[[], datetime] | None = None) -> None:
        self.path = Path(path) if path is not None else default_db_path()
        self._now = now or _local_now
        self._lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(self.path, timeout=10.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA synchronous=NORMAL")
            try:
                with conn:
                    yield conn
            finally:
                conn.close()

    def _stamp(self) -> str:
        return self._now().isoformat()

    def _mastery_entry(self, conn: sqlite3.Connection, item_id: str) -> dict[str, Any] | None:
        baseline = conn.execute("SELECT * FROM mastery_baseline WHERE item_id = ?", (item_id,)).fetchone()
        rows = conn.execute(
            "SELECT overall_score, created_at FROM attempts WHERE item_id = ? ORDER BY id", (item_id,)
        ).fetchall()
        return _fold(baseline, _after_baseline(rows, baseline))

    def _calibration_drift(self, conn: sqlite3.Connection) -> dict[str, Any] | None:
        profile = conn.execute("SELECT * FROM voice_profile WHERE id = 1").fetchone()
        if profile is None:
            return None
        since = datetime.fromisoformat(profile["updated_at"])
        rows = conn.execute(
            "SELECT utterance_median_st, created_at FROM attempts WHERE utterance_median_st IS NOT NULL ORDER BY id"
        ).fetchall()
        recent = [r["utterance_median_st"] for r in rows if datetime.fromisoformat(r["created_at"]) >= since]
        if len(recent) < DRIFT_WINDOW:
            return None
        window = recent[-DRIFT_WINDOW:]
        diff = sum(window) / len(window) - float(hz_to_semitones(profile["f0_median_hz"]))
        if abs(diff) <= DRIFT_THRESHOLD_ST:
            return None
        direction = "higher" if diff > 0 else "lower"
        semitones = round(abs(diff), 1)
        return {
            "direction": direction,
            "semitones": semitones,
            "message": (
                f"Your voice has been sitting {semitones} semitones {direction} than at calibration. "
                "Recalibrate so scoring tracks your current range."
            ),
        }

    def record_attempt(
        self, item: DrillItem, result: Mapping[str, Any], utterance_median_st: float | None
    ) -> dict[str, Any]:
        syllables = list(result.get("syllables") or [])
        stamp = self._stamp()
        score = int(round(float(result.get("overall_score", 0))))
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO attempts (item_id, pair_key, overall_score, all_matched, utterance_median_st, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    item.id,
                    item.pair_key,
                    score,
                    1 if result.get("all_tones_matched") else 0,
                    utterance_median_st,
                    stamp,
                ),
            )
            attempt_id = cursor.lastrowid
            count = len(syllables)
            for index, syllable in enumerate(syllables):
                expected = _tone_or_none(syllable.get("expected_tone"))
                if expected is None or syllable.get("unsure"):
                    continue
                syllable_score = _finite(syllable.get("score"))
                conn.execute(
                    "INSERT INTO syllable_events (attempt_id, expected_tone, detected_tone, position, score, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        attempt_id,
                        expected,
                        _tone_or_none(syllable.get("detected_tone")),
                        _position(index, count),
                        syllable_score,
                        stamp,
                    ),
                )
            entry = None if item.id == CUSTOM_ITEM_ID else self._mastery_entry(conn, item.id)
            drift = self._calibration_drift(conn)
        return {"mastery_entry": entry, "calibration_drift": drift}

    def _all_mastery(self, conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
        baselines = {r["item_id"]: r for r in conn.execute("SELECT * FROM mastery_baseline")}
        grouped: dict[str, list[sqlite3.Row]] = defaultdict(list)
        for row in conn.execute(
            "SELECT item_id, overall_score, created_at FROM attempts WHERE item_id != ? ORDER BY id",
            (CUSTOM_ITEM_ID,),
        ):
            grouped[row["item_id"]].append(row)
        mastery: dict[str, dict[str, Any]] = {}
        for item_id in sorted(set(baselines) | set(grouped)):
            baseline = baselines.get(item_id)
            entry = _fold(baseline, _after_baseline(grouped.get(item_id, []), baseline))
            if entry is not None:
                mastery[item_id] = entry
        return mastery

    @staticmethod
    def _pair_mastery(mastery: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
        pairs: dict[str, dict[str, Any]] = {
            f"{a}-{b}": {"pair_key": f"{a}-{b}", "ema": None, "attempts": 0, "items_tried": 0, "last_at": None}
            for a in (1, 2, 3, 4)
            for b in TONES
        }
        emas: dict[str, list[int]] = defaultdict(list)
        for item_id, entry in mastery.items():
            item = CURRICULUM_BY_ID.get(item_id)
            if item is None or item.category != "pair" or item.pair_key not in pairs:
                continue
            slot = pairs[item.pair_key]
            emas[item.pair_key].append(entry["ema"])
            slot["attempts"] += entry["attempts"]
            slot["items_tried"] += 1
            if entry["last_at"] and (
                slot["last_at"] is None
                or datetime.fromisoformat(entry["last_at"]) > datetime.fromisoformat(slot["last_at"])
            ):
                slot["last_at"] = entry["last_at"]
        for key, values in emas.items():
            pairs[key]["ema"] = round(sum(values) / len(values))
        return pairs

    @staticmethod
    def _confusion(conn: sqlite3.Connection) -> dict[str, Any]:
        counts: Counter[tuple[int, int]] = Counter()
        positions: dict[tuple[int, int], Counter[str]] = defaultdict(Counter)
        for row in conn.execute(
            "SELECT expected_tone, detected_tone, position FROM syllable_events WHERE detected_tone IS NOT NULL"
        ):
            cell = (int(row["expected_tone"]), int(row["detected_tone"]))
            counts[cell] += 1
            positions[cell][row["position"]] += 1
        matrix = {str(e): {str(d): counts[(e, d)] for d in TONES} for e in TONES}
        totals = {str(e): sum(counts[(e, d)] for d in TONES) for e in TONES}
        candidates: list[dict[str, Any]] = []
        for expected in TONES:
            total = totals[str(expected)]
            for detected in TONES:
                count = counts[(expected, detected)]
                if expected == detected or count < INSIGHT_MIN_COUNT or total == 0:
                    continue
                rate = count / total
                if rate < INSIGHT_MIN_RATE:
                    continue
                top_position = positions[(expected, detected)].most_common(1)[0][0]
                candidates.append(
                    {
                        "expected": expected,
                        "detected": detected,
                        "label": f"T{expected}→T{detected}",
                        "count": count,
                        "total": total,
                        "rate": round(rate, 2),
                        "top_position": top_position,
                        "message": (
                            f"When T{expected} is expected you produce T{detected} {round(rate * 100)}% of the time "
                            f"({count}/{total}), mostly in {top_position} position."
                        ),
                        "_sort": (-rate, -count),
                    }
                )
        candidates.sort(key=lambda c: c["_sort"])
        insights = [{k: v for k, v in c.items() if k != "_sort"} for c in candidates[:INSIGHT_LIMIT]]
        return {"matrix": matrix, "totals_by_expected": totals, "insights": insights}

    def _streak(self, conn: sqlite3.Connection) -> dict[str, int]:
        stamps = [r["created_at"] for r in conn.execute("SELECT created_at FROM attempts")]
        days = {datetime.fromisoformat(s).date() for s in stamps}
        today = self._now().date()
        today_takes = sum(1 for s in stamps if datetime.fromisoformat(s).date() == today)
        cursor: date = today if today in days else today - timedelta(days=1)
        current = 0
        while cursor in days:
            current += 1
            cursor -= timedelta(days=1)
        return {"current_days": current, "today_takes": today_takes, "total_takes": len(stamps)}

    @staticmethod
    def _prefs(conn: sqlite3.Connection) -> dict[str, Any]:
        return {r["key"]: json.loads(r["value_json"]) for r in conn.execute("SELECT key, value_json FROM kv_prefs")}

    def _reviews(self, conn: sqlite3.Connection) -> dict[str, Any]:
        rows = [
            (r["item_id"], float(r["overall_score"]), datetime.fromisoformat(r["created_at"]))
            for r in conn.execute("SELECT item_id, overall_score, created_at FROM attempts ORDER BY id")
            if r["item_id"] in CURRICULUM_BY_ID
        ]
        return reviews_summary(schedule(rows), self._now().date())

    def today(self) -> date:
        return self._now().date()

    @staticmethod
    def _history(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
        attempts = [
            dict(r) for r in conn.execute("SELECT id, item_id, overall_score, created_at FROM attempts ORDER BY id")
        ]
        events = [
            dict(r)
            for r in conn.execute(
                "SELECT e.attempt_id, e.expected_tone, e.detected_tone, a.created_at"
                " FROM syllable_events e JOIN attempts a ON a.id = e.attempt_id ORDER BY e.id"
            )
        ]
        return {"attempts": attempts, "events": events}

    def history(self) -> dict[str, list[dict[str, Any]]]:
        with self._connect() as conn:
            return self._history(conn)

    def progress_snapshot(self) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any], date]:
        with self._connect() as conn:
            conn.execute("BEGIN")
            return self._history(conn), self._reviews(conn), self.today()

    def _state(self, conn: sqlite3.Connection) -> dict[str, Any]:
        mastery = self._all_mastery(conn)
        customs = conn.execute("SELECT id, pinyin, hanzi, created_at FROM saved_custom ORDER BY id DESC").fetchall()
        return {
            "profile": _profile_dict(conn.execute("SELECT * FROM voice_profile WHERE id = 1").fetchone()),
            "mastery": mastery,
            "pair_mastery": self._pair_mastery(mastery),
            "confusion": self._confusion(conn),
            "streak": self._streak(conn),
            "saved_custom": [dict(r) for r in customs],
            "prefs": self._prefs(conn),
            "reviews": self._reviews(conn),
        }

    def get_full_state(self) -> dict[str, Any]:
        with self._connect() as conn:
            return self._state(conn)

    def _write_profile(self, conn: sqlite3.Connection, profile: Mapping[str, Any]) -> dict[str, Any]:
        bounds = _valid_range(profile.get("f0_low_hz"), profile.get("f0_high_hz"))
        if bounds is None:
            raise ValueError(f"f0 range must satisfy {F0_MIN_HZ:g} <= low < high <= {F0_MAX_HZ:g}")
        low, high = bounds
        median = _finite(profile.get("f0_median_hz"))
        if median is None or not (low <= median <= high):
            median = math.sqrt(low * high)
        span = _finite(profile.get("semitone_span"))
        if span is None or span <= 0:
            span = 12.0 * math.log2(high / low)
        conn.execute(
            "INSERT INTO voice_profile (id, f0_low_hz, f0_high_hz, f0_median_hz, semitone_span, updated_at)"
            " VALUES (1, ?, ?, ?, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET f0_low_hz = excluded.f0_low_hz, f0_high_hz = excluded.f0_high_hz,"
            " f0_median_hz = excluded.f0_median_hz, semitone_span = excluded.semitone_span,"
            " updated_at = excluded.updated_at",
            (low, high, median, span, self._stamp()),
        )
        stored = _profile_dict(conn.execute("SELECT * FROM voice_profile WHERE id = 1").fetchone())
        assert stored is not None
        return stored

    def save_profile(self, profile: Mapping[str, Any]) -> dict[str, Any]:
        with self._connect() as conn:
            return self._write_profile(conn, profile)

    def delete_profile(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM voice_profile WHERE id = 1")

    def save_prefs(self, prefs: Mapping[str, Any]) -> dict[str, Any]:
        with self._connect() as conn:
            for key, value in prefs.items():
                conn.execute(
                    "INSERT INTO kv_prefs (key, value_json) VALUES (?, ?)"
                    " ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json",
                    (str(key), json.dumps(value)),
                )
            return self._prefs(conn)

    def add_saved_custom(self, pinyin: str, hanzi: str) -> dict[str, Any]:
        stamp = self._stamp()
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO saved_custom (pinyin, hanzi, created_at) VALUES (?, ?, ?)", (pinyin, hanzi, stamp)
            )
            return {"id": cursor.lastrowid, "pinyin": pinyin, "hanzi": hanzi, "created_at": stamp}

    def delete_saved_custom(self, custom_id: int) -> bool:
        with self._connect() as conn:
            return conn.execute("DELETE FROM saved_custom WHERE id = ?", (custom_id,)).rowcount > 0

    def _import_mastery(self, conn: sqlite3.Connection, mastery: Mapping[str, Any]) -> None:
        stamp = self._stamp()
        for item_id, raw in mastery.items():
            if item_id not in CURRICULUM_BY_ID or not isinstance(raw, Mapping):
                continue
            values = [_finite(raw.get(k)) for k in ("ema", "best", "last", "attempts")]
            if any(v is None for v in values):
                continue
            ema, best, last, attempts = (int(round(v)) for v in values if v is not None)
            if attempts < 1:
                continue
            current = self._mastery_entry(conn, item_id)
            if current is not None and current["attempts"] >= attempts:
                continue
            conn.execute(
                "INSERT INTO mastery_baseline (item_id, ema, best, last, attempts, imported_at) VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(item_id) DO UPDATE SET ema = excluded.ema, best = excluded.best, last = excluded.last,"
                " attempts = excluded.attempts, imported_at = excluded.imported_at",
                (
                    item_id,
                    max(0, min(100, ema)),
                    max(0, min(100, best)),
                    max(0, min(100, last)),
                    attempts,
                    stamp,
                ),
            )

    def import_client_state(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        with self._connect() as conn:
            profile = payload.get("profile")
            if isinstance(profile, Mapping) and conn.execute("SELECT 1 FROM voice_profile").fetchone() is None:
                if _valid_range(profile.get("f0_low_hz"), profile.get("f0_high_hz")) is not None:
                    self._write_profile(conn, profile)
            mastery = payload.get("mastery")
            if isinstance(mastery, Mapping):
                self._import_mastery(conn, mastery)
            prefs = payload.get("prefs")
            if isinstance(prefs, Mapping):
                existing = self._prefs(conn)
                for key, value in prefs.items():
                    if str(key) not in existing:
                        conn.execute(
                            "INSERT INTO kv_prefs (key, value_json) VALUES (?, ?)", (str(key), json.dumps(value))
                        )
            return self._state(conn)
