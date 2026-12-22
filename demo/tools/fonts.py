from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
import urllib.request
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FONTS = ROOT / "static" / "fonts"
sys.path.insert(0, str(ROOT))

GOOGLE_FONTS_COMMIT = "4662aa00aa3cbe69de11428b65ead922c2ab9683"
RAW_BASE = f"https://raw.githubusercontent.com/google/fonts/{GOOGLE_FONTS_COMMIT}/ofl"

SOURCES = {
    "onest.ttf": ("onest/Onest%5Bwght%5D.ttf", "966c5c29b4755da84b6854d5c21dd4eaa2420225d0e9874de602de176d4a9f31"),
    "onest-OFL.txt": ("onest/OFL.txt", "071195d8806e226faeee60259c28ca67b458227af5195a73f5cfcab06e3003bc"),
    "noto-sans-sc.ttf": ("notosanssc/NotoSansSC%5Bwght%5D.ttf", "a3041811a78c361b1de50f953c805e0244951c21c5bd412f7232ef0d899af0da"),
    "noto-sans-sc-OFL.txt": ("notosanssc/OFL.txt", "1c05c68c34f9708415aada51f17e1b0092d2cea709bf4a94cd38114f9e73d7d9"),
}

CJK_RE = re.compile("[㐀-䶿一-鿿豈-﫿]")
TEXT_SUFFIXES = (".html", ".js", ".css")
PINYIN_LETTERS = "āáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜü" + "ĀÁǍÀĒÉĚÈĪÍǏÌŌÓǑÒŪÚǓÙǕǗǙǛÜ"
LATIN_RANGES = ((0x20, 0x7E), (0xA0, 0xFF), (0x2010, 0x2027), (0x2030, 0x203A), (0x2190, 0x2193))
CJK_PUNCTUATION = "，。、；：？！（）「」《》·—…"
WGHT_RANGE = (500, 900)
OUTPUTS = ("onest.woff2", "noto-sans-sc.woff2")
LICENSE = "OFL-onest-noto-sans-sc.txt"


def static_text(static_dir: Path) -> str:
    parts = []
    for path in sorted(static_dir.rglob("*")):
        if path.is_file() and path.suffix in TEXT_SUFFIXES and "__pycache__" not in path.parts:
            parts.append(path.read_text(encoding="utf-8"))
    return "\n".join(parts)


def curriculum_text() -> str:
    from tone_coach.curriculum import get_curriculum, get_duels, get_packs
    from tone_coach.scenarios import SCENARIOS

    parts: list[str] = []
    for item in get_curriculum():
        parts.extend(str(value) for value in asdict(item).values())
    for scenario in SCENARIOS:
        parts.append(str(asdict(scenario)))
    for duel in get_duels():
        parts.extend(str(value) for value in asdict(duel).values())
    for pack in get_packs():
        parts.extend([pack.title, pack.description])
    return "\n".join(parts)


def cjk_chars(text: str) -> list[str]:
    return sorted(set(CJK_RE.findall(text)))


def fetch(cache: Path) -> dict[str, Path]:
    cache.mkdir(parents=True, exist_ok=True)
    paths = {}
    for name, (remote, expected) in SOURCES.items():
        path = cache / name
        if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            with urllib.request.urlopen(f"{RAW_BASE}/{remote}", timeout=120) as response:
                path.write_bytes(response.read())
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != expected:
            raise SystemExit(f"sha256 mismatch for {name}: expected {expected}, got {actual}")
        paths[name] = path
    return paths


def subset(source: Path, target: Path, unicodes: set[int]) -> int:
    from fontTools import subset as ft_subset
    from fontTools.ttLib import TTFont
    from fontTools.varLib import instancer

    buffer = io.BytesIO()
    instancer.instantiateVariableFont(TTFont(source), {"wght": WGHT_RANGE}).save(buffer)
    buffer.seek(0)
    font = TTFont(buffer)
    options = ft_subset.Options()
    options.flavor = "woff2"
    options.layout_features = ["kern", "mark", "mkmk", "tnum", "lnum", "ccmp", "locl", "liga", "calt"]
    options.name_IDs = [0, 1, 2, 3, 4, 5, 6, 13, 14]
    options.notdef_outline = True
    options.hinting = False
    options.desubroutinize = True
    subsetter = ft_subset.Subsetter(options)
    subsetter.populate(unicodes=sorted(unicodes))
    subsetter.subset(font)
    target.parent.mkdir(parents=True, exist_ok=True)
    ft_subset.save_font(font, str(target), options)
    cmap = TTFont(target).getBestCmap()
    return len(cmap)


def latin_codepoints() -> set[int]:
    points: set[int] = set()
    for low, high in LATIN_RANGES:
        points.update(range(low, high + 1))
    points.update(ord(ch) for ch in PINYIN_LETTERS)
    return points


def license_text(paths: dict[str, Path]) -> str:
    onest = paths["onest-OFL.txt"].read_text(encoding="utf-8").strip()
    noto = paths["noto-sans-sc-OFL.txt"].read_text(encoding="utf-8").strip()
    weights = f"wght {WGHT_RANGE[0]}-{WGHT_RANGE[1]}"
    return (
        f"Onest (variable, {weights}), subset. Source: google/fonts@{GOOGLE_FONTS_COMMIT} ofl/onest\n\n"
        f"{onest}\n\n"
        f"{'=' * 78}\n\n"
        f"Noto Sans SC (variable, {weights}), subset. Source: google/fonts@{GOOGLE_FONTS_COMMIT} ofl/notosanssc\n\n"
        f"{noto}\n"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the self-hosted font subsets for the app and its demo")
    parser.add_argument("--cache", type=Path, default=ROOT / ".cache" / "fonts")
    parser.add_argument("--out", type=Path, default=FONTS)
    args = parser.parse_args()

    paths = fetch(args.cache)
    text = static_text(ROOT / "static") + "\n" + curriculum_text()
    cjk = cjk_chars(text)
    other = {ord(ch) for ch in text if not CJK_RE.match(ch) and ord(ch) >= 0x20}
    latin = latin_codepoints() | other
    hanzi = {ord(ch) for ch in cjk} | {ord(ch) for ch in CJK_PUNCTUATION}

    out: Path = args.out
    glyphs = {
        "onest.woff2": subset(paths["onest.ttf"], out / "onest.woff2", latin),
        "noto-sans-sc.woff2": subset(paths["noto-sans-sc.ttf"], out / "noto-sans-sc.woff2", hanzi),
    }

    (out / LICENSE).write_text(license_text(paths), encoding="utf-8")
    coverage = {
        "source_commit": GOOGLE_FONTS_COMMIT,
        "sources_sha256": {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in sorted(paths.items())},
        "output_sha256": {name: hashlib.sha256((out / name).read_bytes()).hexdigest() for name in OUTPUTS},
        "glyphs": glyphs,
        "wght_range": list(WGHT_RANGE),
        "cjk": cjk,
    }
    (out / "coverage.json").write_text(json.dumps(coverage, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for name in OUTPUTS:
        print(f"{name}: {(out / name).stat().st_size} bytes")
    print(f"cjk chars: {len(cjk)}")


if __name__ == "__main__":
    main()
