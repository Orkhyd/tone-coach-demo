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
sys.path.insert(0, str(ROOT))

GOOGLE_FONTS_COMMIT = "4662aa00aa3cbe69de11428b65ead922c2ab9683"
RAW_BASE = f"https://raw.githubusercontent.com/google/fonts/{GOOGLE_FONTS_COMMIT}/ofl"

SOURCES = {
    "archivo.ttf": ("archivo/Archivo%5Bwdth,wght%5D.ttf", "0e094a7d3c7c4c25cf1310c4b30014f1dae9332220b1c2c88f4fa996f0b05053"),
    "archivo-OFL.txt": ("archivo/OFL.txt", "108b4e57c9c796d3d38d0428ca7ee39de47ad93187302718d9b2d8864b9b716b"),
    "noto-serif-sc.ttf": ("notoserifsc/NotoSerifSC%5Bwght%5D.ttf", "050080d9255a86808f2945bffac582b31ef32bc36411ce29563b4961670c66f9"),
    "noto-serif-sc-OFL.txt": ("notoserifsc/OFL.txt", "5e0da210fb04058a8c0087985d2d456b931c2579811a49655721d3cf0c36b6d6"),
}

IN_SCOPE_CATEGORIES = frozenset({"single", "pair", "sandhi", "duel"})
CJK_RE = re.compile("[㐀-䶿一-鿿豈-﫿]")
TEXT_SUFFIXES = (".html", ".js", ".css")
PINYIN_LETTERS = "āáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜü" + "ĀÁǍÀĒÉĚÈĪÍǏÌŌÓǑÒŪÚǓÙǕǗǙǛÜ"
LATIN_RANGES = ((0x20, 0x7E), (0xA0, 0xFF), (0x2010, 0x2027), (0x2030, 0x203A), (0x2190, 0x2193))
CJK_PUNCTUATION = "，。、；：？！（）「」《》·—…"
NOTO_WGHT_RANGE = (500, 900)


def static_text(static_dir: Path) -> str:
    parts = []
    for path in sorted(static_dir.rglob("*")):
        if path.is_file() and path.suffix in TEXT_SUFFIXES and "__pycache__" not in path.parts:
            parts.append(path.read_text(encoding="utf-8"))
    return "\n".join(parts)


def curriculum_text() -> str:
    from tone_coach.curriculum import get_curriculum, get_duels, get_packs

    parts: list[str] = []
    for item in get_curriculum():
        if item.category in IN_SCOPE_CATEGORIES:
            parts.extend(str(value) for value in asdict(item).values())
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


def subset(source: Path, target: Path, unicodes: set[int], wght_range: tuple[int, int] | None) -> int:
    from fontTools import subset as ft_subset
    from fontTools.ttLib import TTFont
    from fontTools.varLib import instancer

    font = TTFont(source)
    if wght_range is not None:
        font = instancer.instantiateVariableFont(font, {"wght": wght_range})
        buffer = io.BytesIO()
        font.save(buffer)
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


def font_css() -> str:
    return (
        "@font-face {\n"
        "  font-family: \"Archivo\";\n"
        "  font-style: normal;\n"
        "  font-weight: 100 900;\n"
        "  font-stretch: 62% 125%;\n"
        "  font-display: swap;\n"
        "  src: url(\"archivo.woff2\") format(\"woff2\");\n"
        "}\n"
        "@font-face {\n"
        "  font-family: \"Noto Serif SC\";\n"
        "  font-style: normal;\n"
        f"  font-weight: {NOTO_WGHT_RANGE[0]} {NOTO_WGHT_RANGE[1]};\n"
        "  font-display: swap;\n"
        "  src: url(\"noto-serif-sc.woff2\") format(\"woff2\");\n"
        "}\n"
    )


def license_text(paths: dict[str, Path]) -> str:
    archivo = paths["archivo-OFL.txt"].read_text(encoding="utf-8").strip()
    noto = paths["noto-serif-sc-OFL.txt"].read_text(encoding="utf-8").strip()
    return (
        f"Archivo (variable, wdth + wght), subset. Source: google/fonts@{GOOGLE_FONTS_COMMIT} ofl/archivo\n\n"
        f"{archivo}\n\n"
        f"{'=' * 78}\n\n"
        f"Noto Serif SC (variable, wght 500-900), subset. Source: google/fonts@{GOOGLE_FONTS_COMMIT} ofl/notoserifsc\n\n"
        f"{noto}\n"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the self-hosted font subsets for the static demo")
    parser.add_argument("--cache", type=Path, default=ROOT / ".cache" / "fonts")
    parser.add_argument("--out", type=Path, default=ROOT / "demo" / "fonts")
    args = parser.parse_args()

    paths = fetch(args.cache)
    text = static_text(ROOT / "static") + "\n" + curriculum_text()
    cjk = cjk_chars(text)
    other = {ord(ch) for ch in text if not CJK_RE.match(ch) and ord(ch) >= 0x20}
    latin = latin_codepoints() | other

    out: Path = args.out
    archivo_glyphs = subset(paths["archivo.ttf"], out / "archivo.woff2", latin, None)
    noto_points = latin | {ord(ch) for ch in cjk} | {ord(ch) for ch in CJK_PUNCTUATION}
    noto_glyphs = subset(paths["noto-serif-sc.ttf"], out / "noto-serif-sc.woff2", noto_points, NOTO_WGHT_RANGE)

    (out / "fonts.css").write_text(font_css(), encoding="utf-8")
    (out / "OFL.txt").write_text(license_text(paths), encoding="utf-8")
    coverage = {
        "source_commit": GOOGLE_FONTS_COMMIT,
        "sources_sha256": {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in sorted(paths.items())},
        "output_sha256": {
            name: hashlib.sha256((out / name).read_bytes()).hexdigest() for name in ("archivo.woff2", "noto-serif-sc.woff2")
        },
        "glyphs": {"archivo.woff2": archivo_glyphs, "noto-serif-sc.woff2": noto_glyphs},
        "noto_wght_range": list(NOTO_WGHT_RANGE),
        "cjk": cjk,
    }
    (out / "coverage.json").write_text(json.dumps(coverage, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for name in ("archivo.woff2", "noto-serif-sc.woff2"):
        print(f"{name}: {(out / name).stat().st_size} bytes")
    print(f"cjk chars: {len(cjk)}")


if __name__ == "__main__":
    main()
