from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any
from urllib.parse import quote

import parselmouth
import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import phonemes
from .curriculum import (
    CURRICULUM_BY_ID,
    DrillItem,
    build_item,
    get_curriculum,
    get_duels,
    get_packs,
    parse_numbered_pinyin,
)
from .hanzi import hanzi_chars, hanzi_to_numbered
from .pitch import calibrate_voice_from_audio
from .progress import router as progress_router
from .reference import ROOT_DIR, analyze_samples, reference_analysis, resolve_voice, selected_reference, tts_wav
from .reference_quality import DRILL_CATEGORIES
from .shadow import router as shadow_router
from .sprint import build_sprint
from .storage import Storage, default_db_path
from .talk_api import router as talk_router
from .testset import router as testset_router
from .uploads import decode, profile_from_form, read_upload, utterance_median_st

STATIC_DIR = ROOT_DIR / "static"
MAX_CUSTOM_SYLLABLES = 12
MAX_CUSTOM_TEXT_CHARS = 24

logger = logging.getLogger("tone_coach")


def _preload_enabled() -> bool:
    return not phonemes.asr_skipped() and os.environ.get("TONE_COACH_PRELOAD_ASR") != "0"


def _warm_up_phonemes() -> None:
    try:
        phonemes.warm_up(download=True)
    except Exception as exc:
        logger.warning("phoneme model warm-up failed: %s", exc)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    if _preload_enabled():
        threading.Thread(target=_warm_up_phonemes, name="phoneme-warmup", daemon=True).start()
    yield


app = FastAPI(title="Tone Coach", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.include_router(talk_router)
app.include_router(progress_router)
app.include_router(shadow_router)
app.include_router(testset_router)


class CustomPreviewRequest(BaseModel):
    pinyin: str = ""
    hanzi: str = ""
    voice: str = "female"


class ProfileRequest(BaseModel):
    f0_low_hz: float
    f0_high_hz: float
    f0_median_hz: float | None = None
    semitone_span: float | None = None


class SavedCustomRequest(BaseModel):
    pinyin: str = ""
    hanzi: str = ""


_storage: Storage | None = None


def get_storage() -> Storage:
    global _storage
    path = default_db_path()
    if _storage is None or _storage.path != path:
        _storage = Storage(path)
    return _storage


async def _full_state() -> dict[str, Any]:
    return await asyncio.to_thread(get_storage().get_full_state)


def _curriculum_item(item_id: str) -> DrillItem:
    item = CURRICULUM_BY_ID.get(item_id)
    if item is None:
        raise HTTPException(status_code=404, detail=f"Unknown drill item {item_id!r}.")
    return item


def _custom_item(pinyin: str, hanzi: str) -> tuple[DrillItem, bool]:
    hanzi = hanzi.strip()
    pinyin = pinyin.strip()
    if len(hanzi) > MAX_CUSTOM_TEXT_CHARS:
        raise HTTPException(status_code=422, detail=f"Text must be at most {MAX_CUSTOM_TEXT_CHARS} characters (got {len(hanzi)}).")
    auto = False
    if not pinyin:
        if not hanzi_chars(hanzi):
            raise HTTPException(status_code=422, detail="Enter Chinese characters or numbered pinyin, e.g. 'ni3 hao3'.")
        hanzi = "".join(hanzi_chars(hanzi))
        pinyin = " ".join(hanzi_to_numbered(hanzi))
        auto = True
    bases, _ = parse_numbered_pinyin(pinyin)
    if not 1 <= len(bases) <= MAX_CUSTOM_SYLLABLES:
        raise HTTPException(
            status_code=422,
            detail=f"Enter 1-{MAX_CUSTOM_SYLLABLES} syllables (Chinese characters or numbered pinyin like 'ni3 hao3'); got {len(bases)}.",
        )
    return build_item("custom", "custom", hanzi, pinyin, "Custom phrase"), auto


@app.get("/", response_model=None)
async def index() -> FileResponse | JSONResponse:
    page = STATIC_DIR / "index.html"
    if page.is_file():
        return FileResponse(page)
    return JSONResponse({"app": "Tone Coach", "status": "ok", "ui": "static/index.html not built yet", "docs": "/docs"})


@app.get("/health")
@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/manifest.webmanifest", response_model=None)
async def manifest() -> FileResponse:
    path = STATIC_DIR / "manifest.webmanifest"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="No web manifest.")
    return FileResponse(path, media_type="application/manifest+json")


@app.get("/api/phonemes/status")
async def phonemes_status() -> dict[str, Any]:
    return phonemes.model_status()


@app.get("/api/curriculum")
async def curriculum() -> dict[str, Any]:
    return {
        "items": [item.to_dict() for item in get_curriculum()],
        "duels": [duel.to_dict() for duel in get_duels()],
        "packs": [pack.to_dict() for pack in get_packs()],
    }


@app.get("/api/state")
async def state() -> dict[str, Any]:
    return await _full_state()


@app.put("/api/state/profile")
async def put_profile(body: ProfileRequest) -> dict[str, Any]:
    try:
        await asyncio.to_thread(get_storage().save_profile, body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return await _full_state()


@app.delete("/api/state/profile")
async def delete_profile() -> dict[str, Any]:
    await asyncio.to_thread(get_storage().delete_profile)
    return await _full_state()


@app.put("/api/state/prefs")
async def put_prefs(body: dict[str, Any]) -> dict[str, Any]:
    await asyncio.to_thread(get_storage().save_prefs, body)
    return await _full_state()


@app.post("/api/state/import")
async def import_state(body: dict[str, Any]) -> dict[str, Any]:
    return await asyncio.to_thread(get_storage().import_client_state, body)


@app.post("/api/state/saved-custom")
async def add_saved_custom(body: SavedCustomRequest) -> dict[str, Any]:
    item, _ = _custom_item(body.pinyin, body.hanzi)
    await asyncio.to_thread(get_storage().add_saved_custom, item.pinyin_numbered, item.hanzi)
    return await _full_state()


@app.delete("/api/state/saved-custom/{custom_id}")
async def delete_saved_custom(custom_id: int) -> dict[str, Any]:
    if not await asyncio.to_thread(get_storage().delete_saved_custom, custom_id):
        raise HTTPException(status_code=404, detail=f"No saved custom phrase {custom_id}.")
    return await _full_state()


@app.get("/api/sprint")
async def sprint(length: int = Query(10), seed: int | None = Query(None)) -> dict[str, Any]:
    return await asyncio.to_thread(build_sprint, get_storage(), length, seed)


@app.get("/api/reference/{item_id}")
async def reference(item_id: str, voice: str = Query("female")) -> dict[str, Any]:
    item = _curriculum_item(item_id)
    voice = resolve_voice(voice)
    try:
        result = await reference_analysis(item, voice)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("reference generation failed for %s/%s: %s", item_id, voice, exc)
        raise HTTPException(status_code=503, detail="Native reference audio is unavailable (TTS unreachable).") from exc
    return {
        "item_id": item.id,
        "voice": voice,
        "audio_url": f"/api/reference-audio/{item.id}?voice={voice}",
        "speaker": result["speaker"],
        "contour_verified": result["contour_verified"],
        "contour_points": result["contour_points"],
        "syllables": result["syllables"],
        "syllable_spans_norm": result["syllable_spans_norm"],
        "overall_score": result["overall_score"],
    }


async def _tts_response(text: str, voice: str) -> FileResponse:
    try:
        path = await tts_wav(text, resolve_voice(voice))
    except Exception as exc:
        logger.warning("tts failed for %r: %s", text, exc)
        raise HTTPException(status_code=503, detail="Native reference audio is unavailable (TTS unreachable).") from exc
    return FileResponse(path, media_type="audio/wav")


@app.get("/api/reference-audio/{item_id}")
async def reference_audio(item_id: str, voice: str = Query("female")) -> FileResponse:
    item = _curriculum_item(item_id)
    if item.category in DRILL_CATEGORIES:
        try:
            clip = await selected_reference(item, voice)
        except Exception as exc:
            logger.warning("No checked reference for %s/%s: %s", item_id, voice, exc)
            raise HTTPException(status_code=503, detail="A checked example is unavailable.") from exc
        media = "audio/mpeg" if clip.path.suffix == ".mp3" else "audio/wav"
        return FileResponse(clip.path, media_type=media, headers={"Cache-Control": "no-store"})
    return await _tts_response(item.hanzi, voice)


@app.post("/api/custom/preview")
async def custom_preview(body: CustomPreviewRequest) -> dict[str, Any]:
    item, auto = _custom_item(body.pinyin, body.hanzi)
    hanzi = body.hanzi.strip()
    voice = resolve_voice(body.voice)
    audio_url = f"/api/custom/audio?text={quote(hanzi)}&voice={voice}" if hanzi else None
    return {"item": item.to_dict(), "audio_url": audio_url, "pinyin": item.pinyin_numbered, "auto_pinyin": auto}


@app.get("/api/custom/audio")
async def custom_audio(text: str = Query(""), voice: str = Query("female")) -> FileResponse:
    text = text.strip()
    if not text or len(text) > MAX_CUSTOM_TEXT_CHARS:
        raise HTTPException(status_code=422, detail=f"Text must be 1-{MAX_CUSTOM_TEXT_CHARS} characters.")
    return await _tts_response(text, voice)


@app.post("/api/calibrate")
async def calibrate(audio: Annotated[UploadFile, File()], persist: bool = Form(True)) -> dict[str, Any]:
    samples, sr = await decode(await read_upload(audio))
    try:
        profile = await asyncio.to_thread(calibrate_voice_from_audio, samples, sr)
    except (ValueError, parselmouth.PraatError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    body = profile.to_dict()
    body["persisted"] = False
    if persist:
        try:
            await asyncio.to_thread(get_storage().save_profile, body)
            body["persisted"] = True
        except (ValueError, sqlite3.Error) as exc:
            logger.warning("could not persist voice profile: %s", exc)
    return body


@app.post("/api/analyze")
async def analyze(
    audio: Annotated[UploadFile, File()],
    item_id: str | None = Form(None),
    custom_pinyin: str | None = Form(None),
    custom_hanzi: str | None = Form(None),
    f0_low_hz: float | None = Form(None),
    f0_high_hz: float | None = Form(None),
    f0_median_hz: float | None = Form(None),
    voice: str = Form("female"),
    record_history: bool = Form(True),
) -> dict[str, Any]:
    if item_id and item_id in CURRICULUM_BY_ID:
        item = CURRICULUM_BY_ID[item_id]
    elif (custom_pinyin and custom_pinyin.strip()) or (custom_hanzi and custom_hanzi.strip()):
        item, _ = _custom_item(custom_pinyin or "", custom_hanzi or "")
    elif item_id:
        raise HTTPException(status_code=404, detail=f"Unknown drill item {item_id!r}.")
    else:
        raise HTTPException(status_code=422, detail="Provide item_id, custom_pinyin or custom_hanzi.")

    profile = profile_from_form(f0_low_hz, f0_high_hz, f0_median_hz)

    samples, sr = await decode(await read_upload(audio))
    try:
        result = await asyncio.to_thread(analyze_samples, samples, sr, item, profile)
    except (ValueError, parselmouth.PraatError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    result["utterance_median_st"] = utterance_median_st(result)
    result["mastery_entry"] = None
    result["calibration_drift"] = None
    if record_history:
        try:
            recorded = await asyncio.to_thread(get_storage().record_attempt, item, result, result["utterance_median_st"])
            result["mastery_entry"] = recorded["mastery_entry"]
            result["calibration_drift"] = recorded["calibration_drift"]
        except sqlite3.Error as exc:
            logger.warning("could not record attempt for %s: %s", item.id, exc)

    result["reference_contour_points"] = None
    if item.id in CURRICULUM_BY_ID:
        try:
            ref = await asyncio.wait_for(reference_analysis(item, resolve_voice(voice)), timeout=8.0)
            result["reference_contour_points"] = ref["contour_points"]
        except Exception as exc:
            logger.info("reference contour unavailable for %s: %s", item.id, exc)
    return result


def run() -> None:
    uvicorn.run("tone_coach.server:app", host="0.0.0.0", port=int(os.environ.get("PORT", "8765")))


if __name__ == "__main__":
    run()
