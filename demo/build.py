from __future__ import annotations

import ast
import base64
import hashlib
import html
import io
import json
import os
import re
import shutil
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "demo"
DIST = ROOT / "dist-demo"
CACHE = ROOT / ".cache" / "demo-build"
FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)
FIXED_MTIME = 1767225600

IN_SCOPE_CATEGORIES = ("single", "pair", "sandhi", "duel")
ENGINE_ROOTS = (
    "tone_coach.scorer",
    "tone_coach.pitch",
    "tone_coach.curriculum",
    "tone_coach.praat_np",
    "tone_coach.hanzi",
)

CONTRACT_CSP = (
    "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; connect-src 'self'; img-src 'self' data: blob:; "
    "style-src 'self' 'unsafe-inline'; font-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'"
)
CSP_ADDITIONS = {"media-src": "'self' blob:"}

OMITTED_MODULES = ("hum", "packs", "scenarios", "shadow", "testset", "progress")

STATIC_SUBSTITUTIONS: dict[str, tuple[tuple[str, str], ...]] = {
    "app.js": (
        (
            "`/api/reference-audio/${encodeURIComponent(itemId)}?voice=${encodeURIComponent(voice)}`",
            "window.toneDemo.referenceAudioUrl(itemId, voice)",
        ),
        (
            '"The tone engine is not reachable. Check that the server is running, then try again."',
            '"The tone engine is not available in this browser. Reload the page and try again."',
        ),
        ("`The server answered with status ${status}.`", "`The demo engine answered with status ${status}.`"),
        ('"The server returned an empty curriculum."', '"The demo drill list is empty."'),
        (
            "Open the studio through its HTTPS address (your Pangolin hostname) or on <code>http:&#47;&#47;localhost</code> on the machine running it.",
            "Open the demo through its HTTPS address.",
        ),
    ),
    "modules/insights.js": (
        ("offline · stats kept in this browser until Tower is reachable", "stats are kept in this browser only"),
    ),
    "modules/today.js": (
        (
            'title: "Offline", note: "Takes are kept in this browser until Tower answers"',
            'title: "Saved in this browser", note: "Reset clears your practice history and settings"',
        ),
    ),
    "modules/duels.js": (("Contrast duels arrive with the Tower curriculum update.", "No contrast duels to show."),),
    "modules/sync.js": (
        ("Tower did not answer. Changes stay on this device for now.", "Changes stay on this device."),
        ("Could not remove it from Tower. Try again.", "Could not remove it. Try again."),
        ("Pin phrases you keep coming back to. They sync to Tower.", "Pin phrases you keep coming back to."),
    ),
}

INDEX_REMOVALS: tuple[tuple[str, str], ...] = (
    (
        "tab packs",
        '      <button class="tab" role="tab" type="button" id="tab-packs" aria-controls="panel-packs" aria-selected="false" tabindex="-1" data-tab="packs">packs</button>\n',
    ),
    (
        "talk nav",
        '    <a class="tabbar-link" href="#talk" data-nav="talk">\n      <svg class="icon" aria-hidden="true"><use href="#icon-talk"/></svg>\n      <span>Talk</span>\n    </a>\n',
    ),
    (
        "tab sandbox",
        '      <button class="tab" role="tab" type="button" id="tab-custom" aria-controls="panel-custom" aria-selected="false" tabindex="-1" data-tab="custom">sandbox</button>\n',
    ),
    (
        "hum key",
        '        <button class="key key-hum" id="play-hum" type="button" aria-keyshortcuts="H" aria-label="Hum the pure target pitch" disabled>\n          <svg class="icon" aria-hidden="true"><use href="#icon-hum"/></svg>\n          <span class="key-hum-label">hum</span>\n        </button>\n',
    ),
    ("hum legend", "      <span><kbd>h</kbd> hum</span>\n"),
)

TESTSET_ENTRY_START = '    <section class="testset-entry" aria-labelledby="testset-entry-title">\n'
TESTSET_ENTRY_END = "    </section>\n"
TESTSET_DIALOG_START = '<dialog class="insights testset" id="testset-dialog"'
TESTSET_DIALOG_END = "</dialog>\n\n"

FONT_TAGS = (
    '<link rel="preconnect" href="https://fonts.googleapis.com">\n'
    '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>\n'
    '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Noto+Serif+SC:wght@500;700;900&display=swap">\n'
)
STYLES_LINK = '<link rel="stylesheet" href="/static/surfaces.css?v=10">\n'
FIRST_MODULE_SCRIPT = '<script defer src="/static/modules/sync.js?v=10"></script>\n'
CHARSET_META = '<meta charset="utf-8">\n'
VOICE_LABELS = (
    ("female", '<span lang="zh-Hans" class="voice-han">女</span> Female</span>'),
    ("male", '<span lang="zh-Hans" class="voice-han">男</span> Male</span>'),
)
VOICE_GROUP_OPEN = '<div class="voice-switch" role="radiogroup" aria-label="Example voice">'


class BuildError(Exception):
    pass


def csp_policy() -> str:
    directives = [part.strip() for part in CONTRACT_CSP.split(";")]
    merged = [f"{d} {CSP_ADDITIONS[d.split()[0]]}" if d.split()[0] in CSP_ADDITIONS else d for d in directives]
    seen = {d.split()[0] for d in directives}
    merged.extend(f"{name} {value}" for name, value in CSP_ADDITIONS.items() if name not in seen)
    return "; ".join(merged)


def normalize_base(value: str | None) -> str:
    base = (value or "/").strip() or "/"
    if not base.startswith("/"):
        base = "/" + base
    if not base.endswith("/"):
        base += "/"
    return re.sub(r"/{2,}", "/", base)


def replace_once(text: str, old: str, new: str, label: str) -> str:
    count = text.count(old)
    if count != 1:
        raise BuildError(
            f"demo build: expected exactly one match for {label!r}, found {count}. The source changed; update demo/build.py."
        )
    return text.replace(old, new)


def apply_substitutions(rel_path: str, text: str) -> str:
    for old, new in STATIC_SUBSTITUTIONS.get(rel_path, ()):
        text = replace_once(text, old, new, f"{rel_path}: {old[:60]}")
    return text


def rebase_assets(text: str, base: str) -> str:
    return re.sub(
        r"""(?P<q>["'(=])/(?P<p>static/|manifest\.webmanifest)""", lambda m: f"{m.group('q')}{base}{m.group('p')}", text
    )


def voice_text(label: str) -> str:
    return re.sub(r"\s*\([^)]*\)\s*$", "", label).strip() or label


def cut_block(text: str, start: str, end: str, label: str) -> str:
    begin = text.find(start)
    if begin < 0 or text.count(start) != 1:
        raise BuildError(
            f"demo build: block {label!r} not found exactly once in index.html. The source changed; update demo/build.py."
        )
    finish = text.find(end, begin)
    if finish < 0:
        raise BuildError(f"demo build: end of block {label!r} not found in index.html.")
    return text[:begin] + text[finish + len(end) :]


def rewrite_voice_switch(page: str, voices: dict[str, Any]) -> str:
    for key, label_markup in VOICE_LABELS:
        marker = f'<input type="radio" name="voice" value="{key}"'
        if page.count(marker) != 1:
            raise BuildError(f"demo build: voice radio {key!r} not found exactly once in index.html.")
        if key in voices:
            han = label_markup.split("</span>")[0] + "</span> "
            page = replace_once(
                page,
                label_markup,
                han + html.escape(voice_text(voices[key]["label"])) + "</span>",
                f"voice label {key}",
            )
        else:
            start = page.rfind('<label class="voice-option">', 0, page.index(marker))
            end = page.index("</label>\n", start) + len("</label>\n")
            page = page[:start].rstrip(" ") + page[end:]
    if len(voices) <= 1:
        page = replace_once(page, VOICE_GROUP_OPEN, VOICE_GROUP_OPEN[:-1] + " hidden>", "voice group")
    return page


def rewrite_index(source: str, base: str, voices: dict[str, Any]) -> str:
    page = source
    page = replace_once(page, FONT_TAGS, f'<link rel="stylesheet" href="{base}fonts/fonts.css">\n', "google fonts tags")
    page = replace_once(
        page,
        STYLES_LINK,
        STYLES_LINK + f'<link rel="stylesheet" href="{base}demo.css">\n<script src="{base}boot.js?v=10"></script>\n',
        "styles link",
    )
    page = replace_once(
        page,
        CHARSET_META,
        CHARSET_META + f'<meta http-equiv="Content-Security-Policy" content="{csp_policy()}">\n',
        "charset meta",
    )
    for module in OMITTED_MODULES:
        page = replace_once(
            page, f'<script defer src="/static/modules/{module}.js?v=10"></script>\n', "", f"script {module}"
        )
    for label, block in INDEX_REMOVALS:
        page = replace_once(page, block, "", label)
    page = cut_block(page, TESTSET_ENTRY_START, TESTSET_ENTRY_END, "testset entry")
    page = cut_block(page, TESTSET_DIALOG_START, TESTSET_DIALOG_END, "testset dialog")
    page = rewrite_voice_switch(page, voices)
    page = replace_once(page, '<a class="brand" href="/"', f'<a class="brand" href="{base}"', "brand link")
    return rebase_assets(page, base)


def rewrite_manifest(source: str, base: str) -> str:
    data = json.loads(source)
    data["start_url"] = base
    data["scope"] = base
    for icon in data["icons"]:
        icon["src"] = rebase_assets(f'"{icon["src"]}"', base)[1:-1]
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def module_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level == 1:
                if node.module:
                    found.add(f"tone_coach.{node.module.split('.')[0]}")
                else:
                    found.update(f"tone_coach.{alias.name}" for alias in node.names)
            elif node.module == "tone_coach":
                found.update(f"tone_coach.{alias.name}" for alias in node.names)
            elif node.module and node.module.startswith("tone_coach."):
                found.add(".".join(node.module.split(".")[:2]))
        elif isinstance(node, ast.Import):
            found.update(".".join(a.name.split(".")[:2]) for a in node.names if a.name.startswith("tone_coach."))
    return found


def engine_closure(root: Path = ROOT) -> list[str]:
    package = root / "tone_coach"
    pending = list(ENGINE_ROOTS)
    for engine_file in sorted((root / "demo" / "engine").glob("*.py")):
        pending.extend(module_imports(engine_file))
    seen: set[str] = set()
    files = {"tone_coach/__init__.py"}
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        source = package / f"{name.split('.')[1]}.py"
        if not source.is_file():
            continue
        files.add(f"tone_coach/{source.name}")
        pending.extend(module_imports(source))
        for weight in re.findall(r'with_name\("([^"]+)"\)', source.read_text(encoding="utf-8")):
            if (package / weight).is_file():
                files.add(f"tone_coach/{weight}")
    return sorted(files)


def build_engine_zip(root: Path = ROOT) -> bytes:
    entries = {rel: (root / rel).read_bytes() for rel in engine_closure(root)}
    for engine_file in sorted((root / "demo" / "engine").glob("*.py")):
        entries[engine_file.name] = engine_file.read_bytes()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(entries):
            info = zipfile.ZipInfo(name, FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, entries[name], compresslevel=9)
    return buffer.getvalue()


def curriculum_payload() -> dict[str, Any]:
    sys.path.insert(0, str(ROOT))
    from tone_coach import curriculum

    items = [item for item in curriculum.get_curriculum() if item.category in IN_SCOPE_CATEGORIES]
    ids = {item.id for item in items}
    duels = [duel for duel in curriculum.get_duels() if duel.item_a_id in ids and duel.item_b_id in ids]
    return {"items": [item.to_dict() for item in items], "duels": [duel.to_dict() for duel in duels], "packs": []}


def verify_digest(data: bytes, expected: str) -> bool:
    if expected.startswith("sha512-"):
        return base64.b64encode(hashlib.sha512(data).digest()).decode() == expected[len("sha512-") :]
    return hashlib.sha256(data).hexdigest() == expected


def download(url: str, expected: str, name: str) -> bytes:
    CACHE.mkdir(parents=True, exist_ok=True)
    cached = CACHE / name
    if cached.is_file():
        data = cached.read_bytes()
        if verify_digest(data, expected):
            return data
        cached.unlink()
    with urllib.request.urlopen(url, timeout=120) as response:
        data = response.read()
    if not verify_digest(data, expected):
        raise BuildError(f"demo build: checksum mismatch for {url}. Expected {expected}; refusing to use the download.")
    cached.write_bytes(data)
    return data


def load_pins() -> dict[str, Any]:
    return json.loads((DEMO / "pyodide.json").read_text(encoding="utf-8"))


def pyodide_files(pins: dict[str, Any]) -> dict[str, bytes]:
    spec = pins["pyodide"]
    tarball = download(spec["url"], spec["integrity"], f"pyodide-{spec['version']}.tgz")
    out: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as archive:
        for name in [*spec["files"], spec["lock_file"]]:
            member = archive.extractfile(f"package/{name}")
            if member is None:
                raise BuildError(f"demo build: {name} missing from the pinned pyodide tarball.")
            out[name] = member.read()
    wheels = {wheel["name"]: wheel for wheel in pins["wheels"]}
    lock = json.loads(out[spec["lock_file"]])
    trimmed: dict[str, Any] = {"info": lock["info"], "packages": {}}
    for name in spec["lock_packages"]:
        entry = lock["packages"][name]
        pinned = wheels[name]
        if entry["file_name"] != pinned["file"] or entry["sha256"] != pinned["sha256"]:
            raise BuildError(f"demo build: pyodide.json disagrees with the release lock file for {name}.")
        trimmed["packages"][name] = entry
    out[spec["lock_file"]] = (json.dumps(trimmed, sort_keys=True, separators=(",", ":")) + "\n").encode()
    for wheel in pins["wheels"]:
        out[wheel["file"]] = download(wheel["url"], wheel["sha256"], wheel["file"])
    return out


def write(dist: Path, rel: str, data: bytes) -> None:
    target = dist / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


def static_files(base: str) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    skipped = {"index.html", "manifest.webmanifest", *(f"modules/{m}.js" for m in OMITTED_MODULES)}
    source_root = ROOT / "static"
    for path in sorted(source_root.rglob("*")):
        rel = path.relative_to(source_root).as_posix()
        if not path.is_file() or rel in skipped:
            continue
        data = path.read_bytes()
        if path.suffix in {".js", ".css"}:
            data = rebase_assets(apply_substitutions(rel, data.decode("utf-8")), base).encode("utf-8")
        out[f"static/{rel}"] = data
    for rel in STATIC_SUBSTITUTIONS:
        if f"static/{rel}" not in out:
            raise BuildError(f"demo build: substitution target static/{rel} is not shipped.")
    return out


def voice_files(voices: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, bytes]:
    from tone_coach.reference_quality import reference_issues

    out: dict[str, bytes] = {}
    if not voices:
        raise BuildError("demo build: missing reference voices")
    for key in sorted(voices):
        for item in items:
            item_id = item["id"]
            for suffix in ("json", "mp3"):
                source = DEMO / "voices" / key / f"{item_id}.{suffix}"
                if not source.is_file():
                    raise BuildError(
                        f"demo build: missing voice file {source.relative_to(ROOT)}. Re-render demo/voices with demo/tools/voices.py."
                    )
                out[f"voices/{key}/{item_id}.{suffix}"] = source.read_bytes()
            analysis = json.loads(out[f"voices/{key}/{item_id}.json"])
            issues = reference_issues(item["spoken_tones"], analysis["syllables"])
            if issues:
                raise BuildError(f"demo build: review {key}/{item_id}: {issues}")
    out["voices/voices.json"] = (DEMO / "voices" / "voices.json").read_bytes()
    notice = DEMO / "voices" / "NOTICE.txt"
    if notice.is_file():
        out["voices/NOTICE.txt"] = notice.read_bytes()
    return out


def collect(base: str) -> dict[str, bytes]:
    voices = json.loads((DEMO / "voices" / "voices.json").read_text(encoding="utf-8"))
    payload = curriculum_payload()
    files: dict[str, bytes] = {}
    files.update(static_files(base))
    files["index.html"] = rewrite_index(
        (ROOT / "static" / "index.html").read_text(encoding="utf-8"), base, voices
    ).encode("utf-8")
    files["manifest.webmanifest"] = rewrite_manifest(
        (ROOT / "static" / "manifest.webmanifest").read_text(encoding="utf-8"), base
    ).encode("utf-8")
    for web in sorted((DEMO / "web").iterdir()):
        if web.is_file():
            files[web.name] = web.read_bytes()
    for font in sorted((DEMO / "fonts").iterdir()):
        if font.is_file() and font.name != "coverage.json":
            files[f"fonts/{font.name}"] = font.read_bytes()
    files["curriculum.json"] = (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    files["engine.zip"] = build_engine_zip()
    files.update(voice_files(voices, payload["items"]))
    for name, data in pyodide_files(load_pins()).items():
        files[f"pyodide/{name}"] = data
    return files


def build(base: str | None = None, dist: Path = DIST) -> Path:
    resolved = normalize_base(base if base is not None else os.environ.get("DEMO_BASE"))
    files = collect(resolved)
    if dist.exists():
        shutil.rmtree(dist)
    for rel in sorted(files):
        write(dist, rel, files[rel])
    for path in [*sorted(dist.rglob("*"))]:
        os.utime(path, (FIXED_MTIME, FIXED_MTIME))
    return dist


def main() -> None:
    dist = build()
    total = sum(path.stat().st_size for path in dist.rglob("*") if path.is_file())
    print(f"demo build: {dist.relative_to(ROOT)} ({total / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
