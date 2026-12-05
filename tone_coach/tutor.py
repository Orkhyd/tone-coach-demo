from __future__ import annotations

import importlib.util
import json
import os
import re
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

from .curriculum import parse_numbered_pinyin
from .hanzi import hanzi_chars, hanzi_to_numbered, normalize_base
from .scenarios import Scenario

KEY_ENV = "ANTHROPIC_API_KEY"
MODEL_ENV = "TONE_COACH_TUTOR_MODEL"
DEFAULT_MODEL = "claude-haiku-5-5"
MAX_REPLY_SYLLABLES = 12
MAX_REPLY_CHARS = 24
MAX_NOTE_CHARS = 200
MAX_GLOSS_CHARS = 120
MAX_HISTORY = 12
MAX_OUTPUT_TOKENS = 600
REQUEST_TIMEOUT_S = 20.0
LIMIT_WINDOW_ENV = "TONE_COACH_TUTOR_WINDOW_S"
LIMIT_PER_WINDOW_ENV = "TONE_COACH_TUTOR_PER_WINDOW"
LIMIT_PER_DAY_ENV = "TONE_COACH_TUTOR_PER_DAY"
DEFAULT_WINDOW_S = 600
DEFAULT_PER_WINDOW = 20
DEFAULT_PER_DAY = 200
DAY_S = 86400
PINYIN_TOKEN = re.compile(r"^[a-zA-ZüÜvV]+[1-5]$")
LATIN_OR_DIGIT = re.compile(r"[A-Za-z0-9]")

SYSTEM_PROMPT = (
    "You role-play a Mandarin conversation partner inside a pronunciation coach. "
    "Stay in the character given as the NPC role and in the scenario setting. "
    "Answer the learner in one short, natural Mandarin reply using only HSK 1-3 vocabulary, "
    "at most 12 Chinese syllables, simplified characters, no pinyin or Latin letters inside the hanzi. "
    "Give the reply as hanzi, numbered pinyin (one syllable per character, tone digit 1-5 on every syllable, "
    "neutral tone written 5, for example ni3 hao3) and a short English gloss. "
    "Tone scores come only from the measured syllables provided; never invent or change them. "
    "Optionally add at most one correction: pick one measured syllable that was clearly off "
    "(status off or close, or a sound mismatch; never an unsure syllable, whose tone could not be judged), cite its index exactly as given, and write one short encouraging note "
    "in English about how to fix it. If nothing needs fixing, set correction to null."
)

OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "reply": {
            "type": "object",
            "properties": {
                "hanzi": {"type": "string"},
                "pinyin": {"type": "string"},
                "gloss": {"type": "string"},
            },
            "required": ["hanzi", "pinyin", "gloss"],
            "additionalProperties": False,
        },
        "correction": {
            "anyOf": [
                {
                    "type": "object",
                    "properties": {"syllable_index": {"type": "integer"}, "note": {"type": "string"}},
                    "required": ["syllable_index", "note"],
                    "additionalProperties": False,
                },
                {"type": "null"},
            ]
        },
    },
    "required": ["reply", "correction"],
    "additionalProperties": False,
}


class TutorError(Exception):
    pass


@dataclass(frozen=True)
class TutorReply:
    hanzi: str
    pinyin: str
    gloss: str
    pinyin_source: str
    correction: dict[str, Any] | None


def model_name() -> str:
    return os.environ.get(MODEL_ENV, "").strip() or DEFAULT_MODEL


def sdk_importable() -> bool:
    try:
        return importlib.util.find_spec("anthropic") is not None
    except (ImportError, ValueError):
        return False


def _env_int(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, "").strip())
    except ValueError:
        return default
    return value if value > 0 else default


class RateLimited(Exception):
    def __init__(self, retry_after_s: int, message: str) -> None:
        super().__init__(message)
        self.retry_after_s = retry_after_s
        self.message = message


class TurnLimiter:
    def __init__(self) -> None:
        self._stamps: deque[float] = deque()
        self._lock = threading.Lock()

    def reset(self) -> None:
        with self._lock:
            self._stamps.clear()

    @staticmethod
    def limits() -> dict[str, int]:
        return {
            "window_s": _env_int(LIMIT_WINDOW_ENV, DEFAULT_WINDOW_S),
            "per_window": _env_int(LIMIT_PER_WINDOW_ENV, DEFAULT_PER_WINDOW),
            "per_day": _env_int(LIMIT_PER_DAY_ENV, DEFAULT_PER_DAY),
        }

    def _counts(self, now: float, window_s: int) -> tuple[int, int]:
        while self._stamps and now - self._stamps[0] >= DAY_S:
            self._stamps.popleft()
        in_window = sum(1 for stamp in self._stamps if now - stamp < window_s)
        return in_window, len(self._stamps)

    def snapshot(self) -> dict[str, int]:
        limits = self.limits()
        with self._lock:
            in_window, in_day = self._counts(time.monotonic(), limits["window_s"])
        return {
            **limits,
            "remaining_window": max(0, limits["per_window"] - in_window),
            "remaining_day": max(0, limits["per_day"] - in_day),
        }

    def acquire(self) -> None:
        limits = self.limits()
        now = time.monotonic()
        with self._lock:
            in_window, in_day = self._counts(now, limits["window_s"])
            if in_day >= limits["per_day"]:
                retry = int(DAY_S - (now - self._stamps[0])) + 1
                raise RateLimited(retry, f"Daily free-talk limit reached ({limits['per_day']} turns). Try again later.")
            if in_window >= limits["per_window"]:
                oldest = next(stamp for stamp in self._stamps if now - stamp < limits["window_s"])
                retry = int(limits["window_s"] - (now - oldest)) + 1
                minutes = max(1, limits["window_s"] // 60)
                raise RateLimited(
                    retry,
                    f"Too many free-talk turns ({limits['per_window']} per {minutes} min). Wait a moment and try again.",
                )
            self._stamps.append(now)


limiter = TurnLimiter()


def status(asr_available: bool) -> dict[str, Any]:
    reason: str | None = None
    if not os.environ.get(KEY_ENV, "").strip():
        reason = f"set {KEY_ENV} on the server to enable free talk"
    elif not sdk_importable():
        reason = "the anthropic package is not installed on the server"
    elif not asr_available:
        reason = "speech recognition is unavailable"
    return {"available": reason is None, "model": model_name(), "reason": reason, "rate_limit": limiter.snapshot()}


def make_client() -> Any:
    from anthropic import AsyncAnthropic

    return AsyncAnthropic(timeout=REQUEST_TIMEOUT_S, max_retries=1)


def clean_history(raw: Any) -> list[dict[str, str]]:
    if not isinstance(raw, list):
        return []
    entries: list[dict[str, str]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        speaker = entry.get("speaker")
        hanzi = entry.get("hanzi")
        if speaker not in ("npc", "learner") or not isinstance(hanzi, str) or not hanzi.strip():
            continue
        entries.append({"speaker": speaker, "hanzi": hanzi.strip()[:60]})
    return entries[-MAX_HISTORY:]


def _valid_pinyin(pinyin: Any, hanzi: str) -> bool:
    if not isinstance(pinyin, str):
        return False
    tokens = pinyin.split()
    if not tokens or not all(PINYIN_TOKEN.match(token) for token in tokens):
        return False
    bases, tones = parse_numbered_pinyin(pinyin)
    expected = hanzi_to_numbered(hanzi)
    if len(bases) != len(expected):
        return False
    for base, tone, want in zip(bases, tones, expected, strict=True):
        want_tone = int(want[-1])
        if normalize_base(base) != normalize_base(want) or (tone != want_tone and 5 not in (tone, want_tone)):
            return False
    return True


def _correction(raw: Any, measured: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    index = raw.get("syllable_index")
    note = raw.get("note")
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(measured):
        return None
    if not isinstance(note, str) or not note.strip():
        return None
    syllable = measured[index]
    if syllable.get("status") not in ("off", "close") and syllable.get("sound_matched") is not False:
        return None
    return {
        "syllable_index": index,
        "hanzi": syllable.get("hanzi"),
        "pinyin_spoken": syllable.get("pinyin_spoken"),
        "expected_tone": syllable.get("expected_tone"),
        "detected_tone": syllable.get("detected_tone"),
        "score": syllable.get("score"),
        "note": note.strip()[:MAX_NOTE_CHARS],
    }


def validate_output(data: Any, measured: list[dict[str, Any]]) -> TutorReply:
    if not isinstance(data, dict) or not isinstance(data.get("reply"), dict):
        raise TutorError("tutor output has no reply object")
    reply = data["reply"]
    hanzi = reply.get("hanzi")
    if not isinstance(hanzi, str):
        raise TutorError("tutor reply hanzi is not a string")
    hanzi = hanzi.strip()
    chars = hanzi_chars(hanzi)
    if not 1 <= len(chars) <= MAX_REPLY_SYLLABLES or len(hanzi) > MAX_REPLY_CHARS or LATIN_OR_DIGIT.search(hanzi):
        raise TutorError("tutor reply must be 1-12 Chinese syllables")
    pinyin = reply.get("pinyin")
    if _valid_pinyin(pinyin, hanzi):
        final_pinyin = " ".join(str(pinyin).split())
        source = "model"
    else:
        final_pinyin = " ".join(hanzi_to_numbered(hanzi))
        source = "derived"
    gloss = reply.get("gloss")
    gloss_text = gloss.strip()[:MAX_GLOSS_CHARS] if isinstance(gloss, str) else ""
    return TutorReply(
        hanzi=hanzi,
        pinyin=final_pinyin,
        gloss=gloss_text,
        pinyin_source=source,
        correction=_correction(data.get("correction"), measured),
    )


def build_prompt(
    scenario: Scenario,
    turn_index: int,
    history: list[dict[str, str]],
    transcript: str,
    measured: list[dict[str, Any]],
) -> str:
    turn = scenario.turns[turn_index] if 0 <= turn_index < len(scenario.turns) else None
    npc = turn.npc if turn else scenario.closing
    payload: dict[str, Any] = {
        "scenario": {
            "title": scenario.title,
            "setting": scenario.setting,
            "npc_role": scenario.npc_role,
            "learner_role": scenario.learner_role,
        },
        "current_npc_line": {"hanzi": npc.hanzi, "gloss": npc.gloss},
        "cue": turn.cue if turn else None,
        "accepted_replies": [reply.hanzi for reply in turn.replies] if turn else [],
        "history": history,
        "asr_transcript": transcript,
        "measured_syllables": measured,
    }
    return json.dumps(payload, ensure_ascii=False)


def measured_syllables(analysis: dict[str, Any]) -> list[dict[str, Any]]:
    measured: list[dict[str, Any]] = []
    for syllable in analysis.get("syllables") or []:
        sound = syllable.get("sound") or {}
        entry: dict[str, Any] = {
            "index": syllable.get("index"),
            "hanzi": syllable.get("hanzi"),
            "pinyin_spoken": syllable.get("pinyin_spoken"),
            "expected_tone": syllable.get("expected_tone"),
            "detected_tone": None if syllable.get("unsure") else syllable.get("detected_tone"),
            "score": syllable.get("score"),
            "status": syllable.get("status"),
        }
        if syllable.get("unsure"):
            entry["unsure"] = True
            entry["score"] = None
        if "matched" in sound:
            entry["sound_matched"] = sound.get("matched")
        if sound.get("heard_pinyin"):
            entry["sound_heard_pinyin"] = sound.get("heard_pinyin")
        measured.append(entry)
    return measured


async def reply(
    scenario: Scenario,
    turn_index: int,
    history: list[dict[str, str]],
    transcript: str,
    measured: list[dict[str, Any]],
) -> TutorReply:
    from anthropic import APIError

    client = make_client()
    try:
        response = await client.messages.create(
            model=model_name(),
            max_tokens=MAX_OUTPUT_TOKENS,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": build_prompt(scenario, turn_index, history, transcript, measured)}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": OUTPUT_SCHEMA}},
            thinking={"type": "disabled"},
        )
    except APIError as exc:
        raise TutorError(f"model request failed: {exc}") from exc
    if getattr(response, "stop_reason", None) in ("refusal", "max_tokens"):
        raise TutorError(f"model stopped: {response.stop_reason}")
    text = next((block.text for block in response.content if getattr(block, "type", "") == "text"), "")
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise TutorError("model output is not JSON") from exc
    return validate_output(data, measured)
