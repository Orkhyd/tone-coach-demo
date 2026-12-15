from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
VOICES_DIR = ROOT / "demo" / "voices"
MP3_RATE = 24000
SEED = 20261204
MP3_BITRATE = "48k"
REFERENCE_KEYS = ("contour_points", "syllables", "syllable_spans_norm", "overall_score")
DEMO_CATEGORIES = ("single", "pair", "sandhi", "duel")
VARIANTS = ("plain", "comma", "phon", "phoncomma")
CALIBRATION_PINYIN = "tang1, tang2, tang3, tang4. fei1ji1, xue2xiao4, ke2yi3, da4jia1."
SYLLABLE = re.compile(r"([a-zü]+)([1-5])")
VARIANT_NOTES = {
    "plain": "hanzi",
    "comma": "hanzi followed by a comma",
    "phon": "explicit phonemes from the spoken pinyin",
    "phoncomma": "explicit phonemes from the spoken pinyin, followed by a comma",
}
HOW_TO = "run: python demo/tools/voices.py render ... then python demo/tools/voices.py build ... (see demo/voices/render.json)"

ENGINES: dict[str, dict[str, str]] = {
    "kokoro": {
        "model": "Kokoro-82M v1.1-zh",
        "license": "Apache-2.0",
        "source": "https://huggingface.co/hexgrad/Kokoro-82M-v1.1-zh",
        "repo": "hexgrad/Kokoro-82M-v1.1-zh",
    },
    "melo": {
        "model": "MeloTTS Chinese",
        "license": "MIT",
        "source": "https://github.com/myshell-ai/MeloTTS",
        "repo": "myshell-ai/MeloTTS-Chinese",
    },
}


def text_key(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def demo_items() -> list[Any]:
    from tone_coach.curriculum import get_curriculum

    return [item for item in get_curriculum() if item.category in DEMO_CATEGORIES]


def all_texts() -> list[str]:
    from tone_coach import benchmark, reference
    from tone_coach.curriculum import get_curriculum, is_canonical

    texts = {reference.CALIBRATION_TEXT}
    texts.update(item.hanzi for item in demo_items())
    canonical = [item.id for item in get_curriculum() if is_canonical(item)]
    texts.update(benchmark.item_by_id(i).hanzi for i in canonical)
    texts.update(benchmark.item_by_id(a).hanzi for a, _ in benchmark.NEGATIVE_CASES)
    texts.update(benchmark.item_by_id(a).hanzi for a, _ in benchmark.matrix_cases())
    return sorted(texts)


def strip_id3(data: bytes) -> bytes:
    if data[:3] != b"ID3":
        return data
    size = (data[6] << 21) | (data[7] << 14) | (data[8] << 7) | data[9]
    return data[10 + size :]


def encode_mp3(wav_path: Path) -> bytes:
    proc = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(wav_path),
            "-ac",
            "1",
            "-ar",
            str(MP3_RATE),
            "-c:a",
            "libmp3lame",
            "-b:a",
            MP3_BITRATE,
            "-map_metadata",
            "-1",
            "-fflags",
            "+bitexact",
            "-flags:a",
            "+bitexact",
            "-f",
            "mp3",
            "pipe:1",
        ],
        capture_output=True,
        check=True,
    )
    return strip_id3(proc.stdout)


def decode_reference(mp3: bytes) -> tuple[Any, int]:
    from tone_coach.audio_io import decode_audio_to_wav_bytes

    return decode_audio_to_wav_bytes(mp3, highpass_hz=60)


def calibrate(calibration_mp3: bytes) -> Any:
    from tone_coach.pitch import calibrate_voice_from_audio

    samples, sr = decode_reference(calibration_mp3)
    return calibrate_voice_from_audio(samples, sr)


def analyse(mp3: bytes, item: Any, profile: Any) -> dict[str, Any]:
    from tone_coach.reference import analyze_samples

    samples, sr = decode_reference(mp3)
    result = analyze_samples(samples, sr, item, profile, False)
    return {key: result[key] for key in REFERENCE_KEYS}


def dump_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=float) + "\n"


def spoken_pinyin(item: Any) -> str:
    return "".join(f"{syl.pinyin_base}{syl.spoken_tone}" for syl in item.syllables)


def text_pinyin() -> dict[str, str]:
    from tone_coach import benchmark, reference
    from tone_coach.curriculum import get_curriculum, is_canonical

    mapping = {reference.CALIBRATION_TEXT: CALIBRATION_PINYIN}
    items = list(demo_items())
    canonical = [item.id for item in get_curriculum() if is_canonical(item)]
    items += [benchmark.item_by_id(i) for i in canonical]
    items += [benchmark.item_by_id(a) for a, _ in benchmark.NEGATIVE_CASES]
    items += [benchmark.item_by_id(a) for a, _ in benchmark.matrix_cases()]
    for item in items:
        pinyin = spoken_pinyin(item)
        if mapping.setdefault(item.hanzi, pinyin) != pinyin:
            raise SystemExit(f"{item.hanzi!r} has two spoken pinyin spellings: {mapping[item.hanzi]} and {pinyin}")
    return mapping


def cmd_texts(args: argparse.Namespace) -> None:
    payload = {text: text_pinyin()[text] for text in all_texts()}
    Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=0, sort_keys=True) + "\n", encoding="utf-8")


def syllable_phonemes(base: str, tone: str) -> str:
    from misaki.zh_frontend import ZH_MAP
    from pypinyin.contrib.tone_convert import to_finals_tone3, to_initials

    spelling = f"{base.replace('ü', 'v')}{tone}"
    initial = to_initials(spelling, strict=True)
    final = to_finals_tone3(spelling, strict=True, neutral_tone_with_five=True)
    if re.match(r"i\d", final):
        if initial in ("z", "c", "s"):
            final = "ii" + final[1:]
        elif initial in ("zh", "ch", "sh", "r"):
            final = "iii" + final[1:]
    parts = ([initial] if initial else []) + [final[:-1], final[-1]]
    return "".join(ZH_MAP[part] for part in parts)


def pinyin_to_phonemes(pinyin: str) -> str:
    out = []
    for word in pinyin.split():
        body = word.rstrip(",.!?")
        syllables = SYLLABLE.findall(body)
        if "".join(f"{b}{t}" for b, t in syllables) != body:
            raise SystemExit(f"cannot parse spoken pinyin {word!r}")
        out.append("".join(syllable_phonemes(b, t) for b, t in syllables) + word[len(body) :])
    return " ".join(out)


def variant_input(text: str, pinyin: str, variant: str) -> tuple[str, str]:
    comma = variant.endswith("comma")
    if variant.startswith("phon"):
        return "phonemes", pinyin_to_phonemes(pinyin + ("," if comma else ""))
    return "text", text + ("，" if comma else "")


def _write_wav(path: Path, audio: Any, sr: int) -> None:
    import numpy as np
    import soundfile as sf

    data = np.clip(np.asarray(audio, dtype=np.float32), -1.0, 1.0)
    sf.write(str(path), data, sr, subtype="PCM_16")


class KokoroSession:
    def __init__(self, revision: str | None) -> None:
        import torch
        from huggingface_hub import hf_hub_download
        from kokoro import KModel, KPipeline

        self.torch = torch
        self.revision = revision
        self.repo = ENGINES["kokoro"]["repo"]
        self.download = hf_hub_download
        model = KModel(
            repo_id=self.repo, config=self.fetch("config.json"), model=self.fetch("kokoro-v1_1-zh.pth")
        ).eval()
        self.pipeline = KPipeline(lang_code="z", repo_id=self.repo, model=model)
        self.voices: dict[str, str] = {}

    def fetch(self, name: str) -> str:
        return self.download(self.repo, name, revision=self.revision)

    def synth(self, voice: str, speed: float, text: str, pinyin: str, variant: str) -> Any:
        import numpy as np

        if voice not in self.voices:
            self.voices[voice] = self.fetch(f"voices/{voice}.pt")
        kind, payload = variant_input(text, pinyin, variant)
        self.torch.manual_seed(SEED)
        if kind == "phonemes":
            results = self.pipeline.generate_from_tokens(payload, voice=self.voices[voice], speed=speed)
        else:
            results = self.pipeline(payload, voice=self.voices[voice], speed=speed)
        return np.concatenate([np.asarray(r.audio) for r in results if r.audio is not None])


def _render_kokoro(texts: dict[str, str], args: argparse.Namespace, out: Path) -> None:
    session = KokoroSession(args.revision)
    for text, pinyin in texts.items():
        target = out / f"{text_key(text)}.wav"
        if target.exists():
            continue
        _write_wav(target, session.synth(args.voice, args.speed, text, pinyin, args.variant), 24000)


def _render_melo(texts: dict[str, str], args: argparse.Namespace, out: Path) -> None:
    from huggingface_hub import hf_hub_download
    from melo.api import TTS

    repo = ENGINES["melo"]["repo"]
    model = TTS(
        language="ZH",
        device="cpu",
        config_path=hf_hub_download(repo, "config.json", revision=args.revision),
        ckpt_path=hf_hub_download(repo, "checkpoint.pth", revision=args.revision),
    )
    speaker_id = model.hps.data.spk2id[args.voice]
    for text in texts:
        target = out / f"{text_key(text)}.wav"
        if target.exists():
            continue
        audio = model.tts_to_file(text, speaker_id, None, speed=args.speed, quiet=True)
        _write_wav(target, audio, int(model.hps.data.sampling_rate))


def cmd_render(args: argparse.Namespace) -> None:
    texts: dict[str, str] = json.loads(Path(args.texts).read_text(encoding="utf-8"))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.engine == "kokoro":
        _render_kokoro(texts, args, out)
    else:
        _render_melo(texts, args, out)


def cmd_build(args: argparse.Namespace) -> None:
    from tone_coach import reference

    wavs = Path(args.wavs)
    out = VOICES_DIR / args.key
    out.mkdir(parents=True, exist_ok=True)
    engine = ENGINES[args.engine]

    def mp3_for(text: str) -> bytes:
        path = wavs / f"{text_key(text)}.wav"
        if not path.exists():
            raise SystemExit(f"missing render for {text!r}: {HOW_TO}")
        return encode_mp3(path)

    calibration = mp3_for(reference.CALIBRATION_TEXT)
    (out / "_calibration.mp3").write_bytes(calibration)
    profile = calibrate(calibration)
    items = demo_items()
    for item in items:
        mp3 = mp3_for(item.hanzi)
        (out / f"{item.id}.mp3").write_bytes(mp3)
        (out / f"{item.id}.json").write_text(dump_json(analyse(mp3, item, profile)), encoding="utf-8")

    index_path = VOICES_DIR / "voices.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else {}
    index[args.key] = {
        "label": args.label,
        "model": engine["model"],
        "speaker": args.voice,
        "license": engine["license"],
        "source": engine["source"],
        "profile": {
            "f0_low_hz": round(float(profile.f0_low_hz), 2),
            "f0_high_hz": round(float(profile.f0_high_hz), 2),
            "f0_median_hz": round(float(profile.f0_median_hz), 2),
            "semitone_span": round(float(profile.st_high - profile.st_low), 2),
        },
    }
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    meta_path = VOICES_DIR / "render.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    meta[args.key] = {
        "engine": args.engine,
        "speaker": args.voice,
        "speed": args.speed,
        "variant": args.variant,
        "revision": args.revision,
        "render_sample_rate": args.render_sample_rate,
        "mp3": f"mono {MP3_RATE} Hz {MP3_BITRATE} libmp3lame bitexact",
        "items": len(items),
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    write_notice(index, meta)


def cmd_guide(args: argparse.Namespace) -> None:
    from demo.tools.prosody import checked_take

    meta_path = VOICES_DIR / "render.json"
    meta = json.loads(meta_path.read_bytes())
    index = json.loads((VOICES_DIR / "voices.json").read_bytes())
    key = args.key
    folder = VOICES_DIR / key
    profile = calibrate((folder / "_calibration.mp3").read_bytes())
    updates = {}
    missing = []
    for item in demo_items():
        audio = folder / f"{item.id}.mp3"
        take = checked_take(audio.read_bytes(), item, profile)
        source = "base"
        for directory in args.alternate:
            if take:
                break
            wav = directory / f"{text_key(item.hanzi)}.wav"
            if wav.is_file():
                source = directory.name
                take = checked_take(encode_mp3(wav), item, profile)
        if not take:
            missing.append(item.id)
            continue
        mp3, analysis, reading = take
        if source != "base" or reading != "original":
            updates[item.id] = (mp3, analysis, source, reading)
    if missing:
        raise SystemExit(f"Render additional takes for {key} with --alternate before publishing: {', '.join(missing)}")
    adjustments = meta[key].setdefault("guidance", {})
    for item_id, (mp3, analysis, source, reading) in updates.items():
        (folder / f"{item_id}.mp3").write_bytes(mp3)
        (folder / f"{item_id}.json").write_text(dump_json(analysis), encoding="utf-8")
        adjustments[item_id] = [source, reading]
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    write_notice(index, meta)


def write_notice(index: dict[str, Any], meta: dict[str, Any]) -> None:
    lines = [
        "Tone Coach demo voices: generated offline, shipped as static audio.",
        "No audio is synthesised at runtime and no online TTS service was used.",
        "",
    ]
    for key in sorted(index):
        info, run = index[key], meta[key]
        lines += [
            f"[{key}] {info['label']}",
            f"  model:    {info['model']}",
            f"  licence:  {info['license']}",
            f"  source:   {info['source']}",
            f"  revision: {run['revision']}",
            f"  speaker:  {info['speaker']}",
            f"  speed:    {run['speed']}",
            f"  text:     {VARIANT_NOTES[run['variant']]}",
            f"  guided:   {len(run.get('guidance', {}))} alternate or pitch-guided takes (Praat overlap-add)",
            f"  encoding: {run['mp3']}",
            "",
        ]
    (VOICES_DIR / "NOTICE.txt").write_text("\n".join(lines), encoding="utf-8")


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(description="Render and analyse the demo reference voices.")
    sub = top.add_subparsers(dest="command", required=True)

    texts = sub.add_parser("texts", help="list every text to render (needs tone_coach)")
    texts.add_argument("--out", required=True)
    texts.set_defaults(run=cmd_texts)

    render = sub.add_parser("render", help="synthesise texts to 16-bit WAV (needs the TTS packages)")
    render.add_argument("--engine", choices=sorted(ENGINES), required=True)
    render.add_argument("--voice", required=True)
    render.add_argument("--speed", type=float, required=True)
    render.add_argument("--revision", default=None)
    render.add_argument("--variant", choices=VARIANTS, default="plain")
    render.add_argument("--texts", required=True)
    render.add_argument("--out", required=True)
    render.set_defaults(run=cmd_render)

    build = sub.add_parser("build", help="encode mp3 and write reference json (needs tone_coach, ffmpeg)")
    build.add_argument("--engine", choices=sorted(ENGINES), required=True)
    build.add_argument("--key", required=True)
    build.add_argument("--voice", required=True)
    build.add_argument("--label", required=True)
    build.add_argument("--speed", type=float, required=True)
    build.add_argument("--variant", choices=VARIANTS, default="plain")
    build.add_argument("--revision", required=True)
    build.add_argument("--render-sample-rate", type=int, default=24000)
    build.add_argument("--wavs", required=True)
    build.set_defaults(run=cmd_build)

    guide = sub.add_parser("guide", help="Check all clips and resynthesize unclear tones before publishing.")
    guide.add_argument("--key", choices=("female", "male"), required=True)
    guide.add_argument("--alternate", action="append", type=Path, default=[], help="Additional render directory for this speaker, named by variant and speed. Repeat in preference order.")
    guide.set_defaults(run=cmd_guide)
    return top


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    sys.path.insert(0, str(ROOT))
    args.run(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
