from __future__ import annotations

import random
from collections.abc import Sequence
from typing import Any, Protocol

from .curriculum import DrillItem, DuelSpec, get_curriculum, get_duels

MIN_LENGTH = 4
MAX_LENGTH = 20
ACTIVE_CELLS = 6
LISTEN_RATIO = 0.35
INSIGHT_RATIO = 0.25
REVIEW_RATIO = 0.3
WEAK_CELL_EMA = 70


class StateSource(Protocol):
    def get_full_state(self) -> dict[str, Any]: ...


def _attempts(mastery: dict[str, Any], item_id: str) -> int:
    entry = mastery.get(item_id) or {}
    return int(entry.get("attempts") or 0)


def _top_insight(state: dict[str, Any]) -> dict[str, Any] | None:
    insights = (state.get("confusion") or {}).get("insights") or []
    for insight in insights:
        if isinstance(insight.get("expected"), int):
            return insight
    return None


def _insight_label(insight: dict[str, Any]) -> str:
    label = insight.get("label")
    if label:
        return str(label)
    return f"T{insight.get('expected')}→T{insight.get('detected')}"


def _cell_reason(pair_key: str, pair_mastery: dict[str, Any]) -> str:
    ema = (pair_mastery.get(pair_key) or {}).get("ema")
    if ema is None:
        return f"new word in {pair_key.replace('-', '+')}"
    return f"weakest pair · {round(ema)}"


def _rank_cells(
    items: Sequence[DrillItem],
    pair_mastery: dict[str, Any],
    rng: random.Random,
) -> list[str]:
    keys = sorted({item.pair_key for item in items if item.pair_key})
    ties = {key: rng.random() for key in keys}

    def sort_key(key: str) -> tuple[int, float, str, float]:
        entry = pair_mastery.get(key) or {}
        ema = entry.get("ema")
        if ema is None:
            return (1, 0.0, "", ties[key])
        bucket = 0 if float(ema) < WEAK_CELL_EMA else 2
        return (bucket, float(ema), entry.get("last_at") or "", ties[key])

    return sorted(keys, key=sort_key)


def _order_items(
    items: Sequence[DrillItem],
    mastery: dict[str, Any],
    rng: random.Random,
) -> list[DrillItem]:
    ties = {item.id: rng.random() for item in sorted(items, key=lambda i: i.id)}
    return sorted(items, key=lambda i: (_attempts(mastery, i.id), i.pair_rank or 0, ties[i.id]))


def _pick_insight_items(
    candidates: list[DrillItem],
    count: int,
    cell_order: dict[str, int],
    tone: int,
) -> list[DrillItem]:
    def sort_key(item: DrillItem) -> tuple[int, int]:
        key = item.pair_key or ""
        in_cell = str(tone) in key.split("-")
        return (0 if in_cell else 1, cell_order.get(key, len(cell_order)))

    pool = sorted(candidates, key=sort_key)
    picked: list[DrillItem] = []
    per_cell: dict[str | None, int] = {}
    while pool and len(picked) < count:
        best = min(range(len(pool)), key=lambda idx: (per_cell.get(pool[idx].pair_key, 0), idx))
        item = pool.pop(best)
        per_cell[item.pair_key] = per_cell.get(item.pair_key, 0) + 1
        picked.append(item)
    return picked


def _round_robin(
    ranked_cells: list[str],
    by_cell: dict[str, list[DrillItem]],
    used: set[str],
    need: int,
) -> list[DrillItem]:
    queues = {key: [item for item in by_cell[key] if item.id not in used] for key in ranked_cells}
    picked: list[DrillItem] = []
    active = min(ACTIVE_CELLS, len(ranked_cells))
    while len(picked) < need and active > 0:
        progress = False
        for key in ranked_cells[:active]:
            if queues[key] and len(picked) < need:
                picked.append(queues[key].pop(0))
                progress = True
        if not progress:
            if active >= len(ranked_cells):
                break
            active += 1
    return picked


def _tone_score(duel: DuelSpec, by_id: dict[str, DrillItem], tones: set[int]) -> int:
    spoken: set[int] = set()
    for item_id in (duel.item_a_id, duel.item_b_id):
        item = by_id.get(item_id)
        if item:
            spoken.update(item.spoken_tones)
    return len(tones & spoken)


def _pick_duels(
    duels: Sequence[DuelSpec],
    by_id: dict[str, DrillItem],
    mastery: dict[str, Any],
    insight: dict[str, Any] | None,
    count: int,
    rng: random.Random,
) -> list[DuelSpec]:
    valid = [d for d in duels if d.item_a_id in by_id and d.item_b_id in by_id]
    if not valid or count <= 0:
        return []
    tones: set[int] = set()
    if insight:
        for field in ("expected", "detected"):
            if isinstance(insight.get(field), int):
                tones.add(insight[field])
    ties = {d.id: rng.random() for d in sorted(valid, key=lambda d: d.id)}

    def sort_key(duel: DuelSpec) -> tuple[int, int, float]:
        practised = _attempts(mastery, duel.item_a_id) + _attempts(mastery, duel.item_b_id)
        return (-_tone_score(duel, by_id, tones), practised, ties[duel.id])

    return sorted(valid, key=sort_key)[:count]


def _listen_flags(slots: int, listen: int) -> list[bool]:
    return [((i + 1) * listen) // slots > (i * listen) // slots for i in range(slots)]


def build_sprint(
    storage: StateSource,
    length: int = 10,
    seed: int | None = None,
    items: Sequence[DrillItem] | None = None,
    duels: Sequence[DuelSpec] | None = None,
) -> dict[str, Any]:
    length = max(MIN_LENGTH, min(MAX_LENGTH, length))
    rng = random.Random(seed)
    all_items = list(get_curriculum() if items is None else items)
    all_duels = list(get_duels() if duels is None else duels)
    by_id = {item.id: item for item in all_items}

    state = storage.get_full_state() or {}
    mastery: dict[str, Any] = state.get("mastery") or {}
    pair_mastery: dict[str, Any] = state.get("pair_mastery") or {}
    insight = _top_insight(state)

    wanted_duels = 1 if length < 8 else 2
    chosen_duels = _pick_duels(all_duels, by_id, mastery, insight, wanted_duels, rng)
    slots = length - len(chosen_duels)
    listen_total = min(slots, round(LISTEN_RATIO * length))

    pair_items = [item for item in all_items if item.category == "pair" and item.pair_key]
    by_cell: dict[str, list[DrillItem]] = {}
    for item in _order_items(pair_items, mastery, rng):
        by_cell.setdefault(item.pair_key or "", []).append(item)
    ranked_cells = _rank_cells(pair_items, pair_mastery, rng)
    cell_order = {key: idx for idx, key in enumerate(ranked_cells)}

    reasons: dict[str, str] = {}
    used: set[str] = set()
    insight_picks: list[DrillItem] = []
    insight_count = round(INSIGHT_RATIO * slots) if insight else 0
    if insight and insight_count:
        tone = insight["expected"]
        label = _insight_label(insight)
        candidates = [item for item in _order_items(all_items, mastery, rng) if tone in item.spoken_tones]
        preferred = [item for item in candidates if item in pair_items]
        rest = [item for item in candidates if item not in pair_items]
        insight_picks = _pick_insight_items(preferred, insight_count, cell_order, tone)
        if len(insight_picks) < insight_count:
            insight_picks += rest[: insight_count - len(insight_picks)]
        for item in insight_picks:
            reasons[item.id] = f"{label} blind spot"
            used.add(item.id)

    duel_ids = {i for d in chosen_duels for i in (d.item_a_id, d.item_b_id)}
    due_ids = [str(i) for i in (state.get("reviews") or {}).get("due_item_ids") or []]
    review_pool = [by_id[i] for i in due_ids if i in by_id and i not in used and i not in duel_ids]
    review_picks = review_pool[: min(round(REVIEW_RATIO * slots), len(review_pool))]
    for item in review_picks:
        reasons[item.id] = "due review"
        used.add(item.id)

    base_need = slots - len(insight_picks) - len(review_picks)
    base_picks = _round_robin(ranked_cells, by_cell, used, base_need)
    for item in base_picks:
        reasons[item.id] = _cell_reason(item.pair_key or "", pair_mastery)
        used.add(item.id)

    if len(base_picks) < base_need:
        extras = [item for item in _order_items(all_items, mastery, rng) if item.id not in used]
        for item in extras[: base_need - len(base_picks)]:
            reasons[item.id] = "extra practice"
            used.add(item.id)
            base_picks.append(item)

    chosen = list(base_picks)
    insight_slots: dict[int, DrillItem] = {}
    if insight_picks:
        for j, item in enumerate(insight_picks):
            pos = min(slots - 1, int((j + 0.5) * slots / len(insight_picks)))
            while pos in insight_slots:
                pos = (pos + 1) % slots
            insight_slots[pos] = item
    review_slots: dict[int, DrillItem] = {}
    if review_picks:
        free = [pos for pos in range(slots) if pos not in insight_slots]
        for j, item in enumerate(review_picks):
            review_slots[free[min(len(free) - 1, int((j + 0.5) * len(free) / len(review_picks)))]] = item
    ordered: list[DrillItem] = []
    for pos in range(slots):
        if pos in insight_slots:
            ordered.append(insight_slots[pos])
        elif pos in review_slots:
            ordered.append(review_slots[pos])
        elif chosen:
            ordered.append(chosen.pop(0))
    pool_cycle = list(all_items)
    while len(ordered) < slots and pool_cycle:
        item = pool_cycle[len(ordered) % len(pool_cycle)]
        reasons.setdefault(item.id, "extra practice")
        ordered.append(item)

    flags = _listen_flags(len(ordered), listen_total) if ordered else []
    duel_positions = {round((i + 1) * length / (len(chosen_duels) + 1)) for i in range(len(chosen_duels))}
    steps: list[dict[str, Any]] = []
    step_iter = iter(zip(ordered, flags, strict=False))
    duel_iter = iter(chosen_duels)
    for index in range(length):
        if index in duel_positions:
            duel = next(duel_iter)
            item_a = by_id[duel.item_a_id]
            steps.append(
                {
                    "index": index,
                    "mode": "duel",
                    "item_id": duel.item_a_id,
                    "item_b_id": duel.item_b_id,
                    "duel_id": duel.id,
                    "reason": "minimal-pair contrast",
                    "pair_key": item_a.pair_key,
                }
            )
            continue
        pair = next(step_iter, None)
        if pair is None:
            break
        item, is_listen = pair
        steps.append(
            {
                "index": index,
                "mode": "listen_echo" if is_listen else "speak",
                "item_id": item.id,
                "reason": reasons.get(item.id, "extra practice"),
                "pair_key": item.pair_key,
            }
        )

    for idx, step in enumerate(steps):
        step["index"] = idx

    focus_cells: list[str] = []
    for step in steps:
        key = step["pair_key"]
        if step["mode"] != "duel" and key and key not in focus_cells:
            focus_cells.append(key)
    focus_cells.sort(key=lambda key: cell_order.get(key, len(cell_order)))

    return {
        "length": len(steps),
        "seed": seed,
        "focus": {"pair_keys": focus_cells, "insight": _insight_label(insight) if insight else None},
        "steps": steps,
    }
