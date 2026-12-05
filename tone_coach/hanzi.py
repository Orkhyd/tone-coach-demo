from __future__ import annotations

import re

from pypinyin import Style, lazy_pinyin
from pypinyin.contrib.tone_convert import to_finals, to_initials

CJK_CHAR = re.compile(r"[㐀-䶿一-鿿豈-﫿]")


def hanzi_chars(text: str) -> list[str]:
    return CJK_CHAR.findall(text)


def hanzi_to_numbered(text: str) -> list[str]:
    chars = "".join(hanzi_chars(text))
    if not chars:
        return []
    syllables = lazy_pinyin(chars, style=Style.TONE3, neutral_tone_with_five=True)
    return [syl if syl[-1:].isdigit() else f"{syl}5" for syl in syllables]


def normalize_base(base: str) -> str:
    b = base.strip().lower().replace("ü", "v").rstrip("12345")
    if len(b) > 2 and b.endswith("r"):
        b = b[:-1]
    return b


def split_initial_final(base: str) -> tuple[str, str]:
    b = normalize_base(base)
    return to_initials(b, strict=True), to_finals(b, strict=True, v_to_u=True)
