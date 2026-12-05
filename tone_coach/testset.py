from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile

from .curriculum import CURRICULUM_BY_ID, DrillItem, parse_numbered_pinyin
from .storage import default_db_path
from .uploads import profile_from_form, read_upload

router = APIRouter()

RATINGS = ("same", "unsure", "different")
AUDIO_SUFFIXES = (".wav", ".webm", ".ogg", ".m4a", ".mp3", ".mp4")
DEFAULT_AUDIO_SUFFIX = ".audio"
ORDER_SALT = "testset-v5"
MANIFEST_VERSION = 1

SAME_ITEMS: tuple[str, ...] = (
    "single-ma1", "single-ma3", "single-ma4", "single-shi2", "single-shi4", "single-mai3", "duel-ba-eight",
    "pair-1-2", "pair-1-4", "pair-2-1", "pair-2-3", "pair-3-1", "pair-3-2", "pair-3-3", "pair-4-1", "pair-4-4",
    "pair-1-5", "sandhi-budui", "pack-essentials-meiwenti", "pack-essentials-xiexieni",
    "pack-sentences-huochezhan", "pack-sentences-bingkafei", "pack-sentences-tingbudong",
    "pack-sentences-zaishuoyibian", "pack-sentences-taiguile", "pack-sentences-tianqi",
    "pack-sentences-zuoshenme", "pack-sentences-badianjian", "pack-sentences-xishoujian",
    "pack-sentences-bangzhu",
)

SWAPS: tuple[tuple[str, str], ...] = (
    ("single-ma4", "single-ma1"),
    ("single-ma3", "single-ma2"),
    ("single-ma1", "single-ma3"),
    ("single-ma2", "single-ma4"),
    ("single-shi1", "single-shi4"),
    ("single-shi3", "single-shi2"),
    ("single-mai4", "single-mai3"),
    ("duel-ba-eight", "duel-ba-dad"),
    ("sandhi-shuijiao-sleep", "sandhi-shuijiao-dumpling"),
    ("sandhi-shuijiao-dumpling", "sandhi-shuijiao-sleep"),
    ("duel-xiongmao-chest", "duel-xiongmao-panda"),
    ("duel-xiongmao-panda", "duel-xiongmao-chest"),
    ("duel-qingwen-kiss", "duel-qingwen-ask"),
    ("duel-qingwen-ask", "duel-qingwen-kiss"),
    ("duel-yanjing-eyes", "duel-yanjing-glasses"),
    ("duel-yanjing-glasses", "duel-yanjing-eyes"),
    ("duel-lianxi-contact", "duel-lianxi-practice"),
    ("duel-lianxi-practice", "duel-lianxi-contact"),
    ("duel-tongzhi-comrade", "duel-tongzhi-notice"),
    ("duel-tongzhi-notice", "duel-tongzhi-comrade"),
)


@dataclass(frozen=True)
class Prompt:
    id: str
    index: int
    reference_id: str
    scored_id: str

    @property
    def reference(self) -> DrillItem:
        return CURRICULUM_BY_ID[self.reference_id]

    @property
    def scored(self) -> DrillItem:
        return CURRICULUM_BY_ID[self.scored_id]

    @property
    def truth_tones(self) -> list[int]:
        return list(self.reference.spoken_tones)

    @property
    def differs(self) -> bool:
        return self.reference_id != self.scored_id


def _order_key(reference_id: str, scored_id: str) -> str:
    return hashlib.sha256(f"{ORDER_SALT}|{reference_id}|{scored_id}".encode()).hexdigest()


def syllable_bases(item: DrillItem) -> list[str]:
    return parse_numbered_pinyin(item.pinyin_numbered)[0]


def _interleave(same: list[tuple[str, str]], different: list[tuple[str, str]]) -> list[tuple[str, str]]:
    total = len(same) + len(different)
    ordered: list[tuple[str, str]] = []
    same_iter, diff_iter = iter(same), iter(different)
    for position in range(total):
        due = (position + 1) * len(different) // total > position * len(different) // total
        ordered.append(next(diff_iter) if due else next(same_iter))
    return ordered


@cache
def build_prompts() -> tuple[Prompt, ...]:
    same = sorted(((item_id, item_id) for item_id in SAME_ITEMS), key=lambda pair: _order_key(*pair))
    different = sorted(SWAPS, key=lambda pair: _order_key(*pair))
    ordered = _interleave(same, different)
    return tuple(Prompt(f"t{index:02d}", index, ref, scored) for index, (ref, scored) in enumerate(ordered, start=1))


def prompts_by_id() -> dict[str, Prompt]:
    return {prompt.id: prompt for prompt in build_prompts()}


def testset_dir() -> Path:
    override = os.environ.get("TONE_COACH_TESTSET_DIR", "").strip()
    return Path(override) if override else default_db_path().parent / "testset"


def _record_path(root: Path, prompt_id: str) -> Path:
    return root / f"{prompt_id}.json"


def _audio_suffix(filename: str | None) -> str:
    suffix = Path(filename or "").suffix.lower()
    return suffix if suffix in AUDIO_SUFFIXES else DEFAULT_AUDIO_SUFFIX


def _write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _read_record(path: Path) -> dict[str, Any] | None:
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def load_records(root: Path) -> list[dict[str, Any]]:
    if not root.is_dir():
        return []
    records: list[dict[str, Any]] = []
    for prompt in build_prompts():
        record = _read_record(_record_path(root, prompt.id))
        if record is not None and (root / str(record.get("audio_file", ""))).is_file():
            records.append(record)
    return records


def save_take(
    root: Path,
    prompt: Prompt,
    raw: bytes,
    filename: str | None,
    rating: str,
    profile: dict[str, float] | None,
    voice: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    root.mkdir(parents=True, exist_ok=True)
    previous = _read_record(_record_path(root, prompt.id))
    attempts = int(previous.get("attempts", 0)) + 1 if previous else 1
    audio_file = f"{prompt.id}{_audio_suffix(filename)}"
    for stale in root.glob(f"{prompt.id}.*"):
        if stale.suffix != ".json" and stale.name != audio_file:
            stale.unlink(missing_ok=True)
    _write_atomic(root / audio_file, raw)
    record: dict[str, Any] = {
        "prompt_id": prompt.id,
        "index": prompt.index,
        "reference_item_id": prompt.reference_id,
        "scored_item_id": prompt.scored_id,
        "truth_tones": prompt.truth_tones,
        "target_tones": list(prompt.scored.spoken_tones),
        "self_rating": rating,
        "voice_profile": profile,
        "reference_voice": voice,
        "audio_file": audio_file,
        "bytes": len(raw),
        "attempts": attempts,
        "recorded_at": (now or datetime.now(UTC)).isoformat(timespec="seconds"),
    }
    _write_atomic(_record_path(root, prompt.id), json.dumps(record, ensure_ascii=False, indent=1).encode("utf-8"))
    return record


def build_status(root: Path) -> dict[str, Any]:
    records = {record["prompt_id"]: record for record in load_records(root)}
    prompts = build_prompts()
    next_prompt = next((prompt for prompt in prompts if prompt.id not in records), None)
    ratings = {rating: sum(1 for r in records.values() if r["self_rating"] == rating) for rating in RATINGS}
    return {
        "total": len(prompts),
        "done": len(records),
        "next_index": next_prompt.index if next_prompt else None,
        "ratings": ratings,
        "takes": {
            prompt_id: {"self_rating": r["self_rating"], "recorded_at": r["recorded_at"], "attempts": r["attempts"]}
            for prompt_id, r in records.items()
        },
    }


def build_export(root: Path, now: datetime | None = None) -> bytes:
    records = load_records(root)
    manifest = {
        "version": MANIFEST_VERSION,
        "exported_at": (now or datetime.now(UTC)).isoformat(timespec="seconds"),
        "total_prompts": len(build_prompts()),
        "takes": [{**record, "audio_file": f"audio/{record['audio_file']}"} for record in records],
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
        for record in records:
            archive.write(root / record["audio_file"], f"audio/{record['audio_file']}")
    return buffer.getvalue()


def prompt_view(prompt: Prompt) -> dict[str, Any]:
    return {"id": prompt.id, "index": prompt.index, "item": prompt.reference.to_dict()}


@router.get("/api/testset/prompts")
async def testset_prompts() -> dict[str, Any]:
    prompts = build_prompts()
    return {"total": len(prompts), "prompts": [prompt_view(prompt) for prompt in prompts]}


@router.get("/api/testset/status")
async def testset_status() -> dict[str, Any]:
    return await asyncio.to_thread(build_status, testset_dir())


@router.post("/api/testset/take")
async def testset_take(
    audio: Annotated[UploadFile, File()],
    prompt_id: str = Form(...),
    self_rating: str = Form(...),
    voice: str = Form("female"),
    f0_low_hz: float | None = Form(None),
    f0_high_hz: float | None = Form(None),
    f0_median_hz: float | None = Form(None),
) -> dict[str, Any]:
    prompt = prompts_by_id().get(prompt_id)
    if prompt is None:
        raise HTTPException(status_code=404, detail=f"Unknown test prompt {prompt_id!r}.")
    if self_rating not in RATINGS:
        raise HTTPException(status_code=422, detail=f"self_rating must be one of {', '.join(RATINGS)}.")
    profile = profile_from_form(f0_low_hz, f0_high_hz, f0_median_hz)
    stored_profile = (
        {"f0_low_hz": profile.f0_low_hz, "f0_high_hz": profile.f0_high_hz, "f0_median_hz": profile.f0_median_hz}
        if profile
        else None
    )
    raw = await read_upload(audio)
    root = testset_dir()
    await asyncio.to_thread(save_take, root, prompt, raw, audio.filename, self_rating, stored_profile, voice)
    return await asyncio.to_thread(build_status, root)


@router.get("/api/testset/export")
async def testset_export() -> Response:
    data = await asyncio.to_thread(build_export, testset_dir())
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return Response(
        data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="tone-testset-{stamp}.zip"'},
    )
