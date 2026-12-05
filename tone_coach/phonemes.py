from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass, field
from math import gcd
from pathlib import Path
from typing import Any

import numpy as np

from .curriculum import DrillItem, numbered_to_marked
from .hanzi import CJK_CHAR, hanzi_to_numbered, normalize_base, split_initial_final

log = logging.getLogger("tone_coach")

ROOT_DIR = Path(__file__).resolve().parent.parent
MODEL_NAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09"
MODEL_DIR = Path(os.environ.get("TONE_COACH_MODEL_DIR", str(ROOT_DIR / ".cache" / "models")))
MODEL_FILES = ("model.int8.onnx", "tokens.txt")
MODEL_URL = f"https://huggingface.co/csukuangfj/{MODEL_NAME}/resolve/main/"
SKIP_ENV = "TONE_COACH_SKIP_ASR"
TARGET_SR = 16000
SOUND_OK_SCORE = 85

_load_lock = threading.Lock()
_decode_lock = threading.Lock()
_download_lock = threading.Lock()
_recognizer: Any = None
_recognizer_path: Path | None = None
_load_error: str | None = None
_loading = False


@dataclass
class HeardToken:
    char: str
    base: str
    pinyin: str
    start_s: float


@dataclass
class Recognition:
    text: str
    tokens: list[HeardToken] = field(default_factory=list)


@dataclass
class SoundReport:
    available: bool
    heard_text: str | None = None
    sound_score: int | None = None
    syllables: list[dict[str, Any] | None] = field(default_factory=list)
    summary: str | None = None
    detail: str | None = None
    anchors: list[float] | None = None


def asr_skipped() -> bool:
    return os.environ.get(SKIP_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def _model_root() -> Path:
    env = os.environ.get("TONE_COACH_MODEL_DIR")
    return Path(env) if env else MODEL_DIR


def _model_folder() -> Path:
    return _model_root() / MODEL_NAME


def _files_present(folder: Path) -> bool:
    return all((folder / name).is_file() and (folder / name).stat().st_size > 0 for name in MODEL_FILES)


def _download_file(name: str, dest: Path) -> None:
    import httpx

    part = dest.with_name(dest.name + ".part")
    try:
        with httpx.stream("GET", MODEL_URL + name, follow_redirects=True, timeout=60.0) as resp:
            resp.raise_for_status()
            with part.open("wb") as fh:
                for chunk in resp.iter_bytes(1 << 20):
                    fh.write(chunk)
        os.replace(part, dest)
    finally:
        part.unlink(missing_ok=True)


def ensure_model(download: bool = True) -> Path | None:
    folder = _model_folder()
    if _files_present(folder):
        return folder
    if not download:
        return None
    with _download_lock:
        if _files_present(folder):
            return folder
        try:
            folder.mkdir(parents=True, exist_ok=True)
            for name in MODEL_FILES:
                target = folder / name
                if not (target.is_file() and target.stat().st_size > 0):
                    _download_file(name, target)
        except Exception as exc:
            log.warning("phoneme model download failed: %s", exc)
            return None
    return folder if _files_present(folder) else None


def _load_recognizer(folder: Path) -> Any:
    global _recognizer, _recognizer_path, _load_error, _loading
    with _load_lock:
        if _recognizer is not None and _recognizer_path == folder:
            return _recognizer
        _loading = True
        try:
            import sherpa_onnx

            _recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(folder / MODEL_FILES[0]),
                tokens=str(folder / MODEL_FILES[1]),
                num_threads=2,
                language="zh",
                use_itn=False,
            )
            _recognizer_path = folder
            _load_error = None
        except Exception as exc:
            _recognizer = None
            _recognizer_path = None
            _load_error = f"{type(exc).__name__}: {exc}"
            log.warning("phoneme recognizer unavailable: %s", _load_error)
        finally:
            _loading = False
        return _recognizer


def model_status() -> dict[str, Any]:
    folder = _model_folder()
    downloaded = _files_present(folder)
    reason: str | None = None
    if asr_skipped():
        reason = f"disabled by {SKIP_ENV}"
    elif not downloaded:
        reason = "model not downloaded"
    elif _load_error:
        reason = _load_error
    else:
        try:
            import importlib.util

            if importlib.util.find_spec("sherpa_onnx") is None:
                reason = "sherpa-onnx is not installed"
        except (ImportError, ValueError) as exc:
            reason = f"sherpa-onnx is not importable: {exc}"
    return {
        "available": reason is None,
        "downloaded": downloaded,
        "loading": _loading,
        "model": MODEL_NAME,
        "reason": reason,
    }


def warm_up(download: bool = True) -> bool:
    try:
        if asr_skipped():
            return False
        folder = ensure_model(download=download)
        if folder is None:
            return False
        return _load_recognizer(folder) is not None
    except Exception as exc:
        log.warning("phoneme warm-up failed: %s", exc)
        return False


def _to_16k_mono(samples: np.ndarray, sr: int) -> np.ndarray:
    x = np.asarray(samples, dtype=np.float32)
    if x.ndim > 1:
        x = np.mean(x, axis=1).astype(np.float32)
    if sr != TARGET_SR and len(x) > 1:
        from scipy.signal import resample_poly

        g = gcd(int(sr), TARGET_SR)
        x = resample_poly(x, TARGET_SR // g, int(sr) // g).astype(np.float32)
    return np.ascontiguousarray(x, dtype=np.float32)


def _build_tokens(texts: list[str], starts: list[float]) -> list[HeardToken]:
    chars: list[str] = []
    times: list[float] = []
    for text, start in zip(texts, starts, strict=False):
        for ch in CJK_CHAR.findall(text):
            chars.append(ch)
            times.append(float(start))
    numbered = hanzi_to_numbered("".join(chars))
    return [
        HeardToken(char=ch, base=normalize_base(num), pinyin=numbered_to_marked(num), start_s=t)
        for ch, num, t in zip(chars, numbered, times, strict=False)
    ]


def recognition_from_text(text: str, starts: list[float] | None = None) -> Recognition:
    chars = CJK_CHAR.findall(text)
    times = list(starts) if starts is not None else [0.0] * len(chars)
    if len(times) < len(chars):
        times += [times[-1] if times else 0.0] * (len(chars) - len(times))
    return Recognition(text="".join(chars), tokens=_build_tokens(chars, times))


def recognize(samples: np.ndarray, sr: int) -> Recognition | None:
    try:
        if asr_skipped():
            return None
        folder = ensure_model(download=False)
        if folder is None:
            return None
        rec = _load_recognizer(folder)
        if rec is None:
            return None
        wave = _to_16k_mono(samples, sr)
        if len(wave) < TARGET_SR // 10:
            return None
        with _decode_lock:
            stream = rec.create_stream()
            stream.accept_waveform(TARGET_SR, wave)
            rec.decode_stream(stream)
            result = stream.result
        tokens = [str(t) for t in result.tokens]
        stamps = [float(t) for t in result.timestamps]
        if len(stamps) < len(tokens):
            stamps += [stamps[-1] if stamps else 0.0] * (len(tokens) - len(stamps))
        heard = _build_tokens(tokens, stamps)
        return Recognition(text="".join(t.char for t in heard), tokens=heard)
    except Exception as exc:
        log.warning("phoneme recognition failed: %s", exc)
        return None


ASPIRATION_PAIRS = {("p", "b"), ("t", "d"), ("k", "g"), ("q", "j"), ("c", "z"), ("ch", "zh")}
RETROFLEX_PAIRS = {("zh", "z"), ("ch", "c"), ("sh", "s")}
RETROFLEX = {"zh", "ch", "sh"}
FLAT = {"z", "c", "s"}
PALATAL = {"j", "q", "x"}
FINAL_DISPLAY = {"uei": "ui", "iou": "iu", "uen": "un"}
NOT_HEARD_NOTE = "not heard — say every syllable clearly"


def _fin(final: str) -> str:
    return FINAL_DISPLAY.get(final, final)


def _initial_note(heard: str, expected: str) -> str:
    head = f"sound: {heard or '∅'} ≠ {expected or '∅'}"
    if (expected, heard) in ASPIRATION_PAIRS:
        return f"{head} — add a strong puff of air for {expected}"
    if (heard, expected) in ASPIRATION_PAIRS:
        return f"{head} — hold back the puff of air for {expected}, no breath"
    if expected in RETROFLEX and heard in FLAT:
        return f"{head} — curl the tongue tip back for {expected}"
    if expected in FLAT and heard in RETROFLEX:
        return f"{head} — keep the tongue tip flat behind the teeth for {expected}, don't curl it back"
    if expected in PALATAL and (heard in RETROFLEX or heard in FLAT):
        return f"{head} — smile and press the flat of the tongue against the hard palate for {expected}, tip down"
    if heard in PALATAL and (expected in RETROFLEX or expected in FLAT):
        return f"{head} — don't spread into a smile: {expected} is made with the tongue tip, not the blade"
    if {heard, expected} == {"l", "n"}:
        return f"{head} — {'n: send air through the nose' if expected == 'n' else 'l: let air flow around the sides of the tongue'}"
    if {heard, expected} == {"f", "h"}:
        return f"{head} — {'f: upper teeth on the lower lip' if expected == 'f' else 'h: just breathe from the throat, lips apart'}"
    if {heard, expected} == {"r", "l"}:
        return f"{head} — {'r: curl the tongue back without touching' if expected == 'r' else 'l: touch the tongue tip behind the upper teeth'}"
    return f"{head} — the initial should be {expected or 'empty (start straight on the vowel)'}"


def _final_note(heard: str, expected: str) -> str:
    h, e = _fin(heard), _fin(expected)
    head = f"sound: {h} ≠ {e}"
    if heard.replace("ü", "u") == expected.replace("ü", "u") and heard != expected:
        if expected.startswith("ü") or "ü" in expected:
            return f"{head} — round your lips but keep the tongue high and forward as for i"
        return f"{head} — pull the tongue back and relax it for u, lips rounded"
    if heard + "g" == expected:
        return f"{head} — end with the back of the tongue raised (ng), don't touch the tooth ridge"
    if expected + "g" == heard:
        return f"{head} — finish with the tongue tip touching the tooth ridge (n), don't add ng"
    return f"{head} — the final should be {e}"


def _split(base: str) -> tuple[str, str]:
    try:
        return split_initial_final(base)
    except Exception:
        return "", base


def _sub_credit(exp: str, got: str) -> tuple[float, bool, bool]:
    if exp == got:
        return 1.0, True, True
    ie, fe = _split(exp)
    ig, fg = _split(got)
    i_ok = ie == ig
    f_ok = fe == fg
    partial = (i_ok and bool(ie)) or f_ok
    return (0.5 if partial else 0.0), i_ok, f_ok


def _align(expected: list[str], heard: list[str]) -> list[int | None]:
    n, m = len(expected), len(heard)
    cost = np.zeros((n + 1, m + 1))
    cost[:, 0] = np.arange(n + 1)
    cost[0, :] = np.arange(m + 1)
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            credit = _sub_credit(expected[i - 1], heard[j - 1])[0]
            sub = 1.0 - credit
            cost[i, j] = min(cost[i - 1, j - 1] + sub, cost[i - 1, j] + 1.0, cost[i, j - 1] + 1.0)
    mapping: list[int | None] = [None] * n
    i, j = n, m
    while i > 0 and j > 0:
        credit = _sub_credit(expected[i - 1], heard[j - 1])[0]
        if abs(cost[i, j] - (cost[i - 1, j - 1] + 1.0 - credit)) < 1e-9:
            mapping[i - 1] = j - 1
            i -= 1
            j -= 1
        elif abs(cost[i, j] - (cost[i - 1, j] + 1.0)) < 1e-9:
            i -= 1
        else:
            j -= 1
    return mapping


def check_sounds(item: DrillItem, recognition: Recognition | None) -> SoundReport:
    if recognition is None:
        return SoundReport(available=False)

    specs = item.syllables
    expected = [normalize_base(s.pinyin_base) for s in specs]
    heard_tokens = recognition.tokens
    mapping = _align(expected, [t.base for t in heard_tokens])

    syllables: list[dict[str, Any] | None] = []
    credits: list[float] = []
    for exp, j in zip(expected, mapping, strict=True):
        if j is None:
            credits.append(0.0)
            syllables.append(
                {
                    "available": True,
                    "matched": False,
                    "heard_pinyin": None,
                    "initial_ok": False,
                    "final_ok": False,
                    "note": NOT_HEARD_NOTE,
                }
            )
            continue
        tok = heard_tokens[j]
        credit, i_ok, f_ok = _sub_credit(exp, tok.base)
        credits.append(credit)
        note: str | None = None
        if exp != tok.base:
            ie, fe = _split(exp)
            ig, fg = _split(tok.base)
            parts: list[str] = []
            if not i_ok:
                parts.append(_initial_note(ig, ie))
            if not f_ok:
                final_note = _final_note(fg, fe)
                parts.append(final_note if not parts else final_note.replace("sound: ", "final ", 1))
            note = "; ".join(parts) if parts else f"sound: {tok.base} ≠ {exp}"
        syllables.append(
            {
                "available": True,
                "matched": exp == tok.base,
                "heard_pinyin": tok.pinyin,
                "initial_ok": i_ok,
                "final_ok": f_ok,
                "note": note,
            }
        )

    score = int(round(100.0 * float(np.mean(credits)))) if credits else None
    heard_text = recognition.text
    heard_label = " ".join(t.pinyin for t in heard_tokens)
    expected_label = " ".join(s.pinyin_spoken for s in specs)
    shown = f"{heard_text} {heard_label}".strip() if heard_text else "nothing clear"
    detail = f"{expected_label} (heard: {shown})"
    summary = None if score is None or score >= SOUND_OK_SCORE else f"The sounds didn't match {detail}."

    anchors: list[float] | None = None
    if specs and all(j is not None for j in mapping):
        starts = [heard_tokens[j].start_s for j in mapping if j is not None]
        if all(b > a for a, b in zip(starts, starts[1:], strict=False)):
            anchors = starts

    return SoundReport(
        available=True,
        heard_text=heard_text,
        sound_score=score,
        syllables=syllables,
        summary=summary,
        detail=detail,
        anchors=anchors,
    )
