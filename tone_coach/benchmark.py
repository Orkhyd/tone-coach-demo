from __future__ import annotations

import asyncio
import hashlib
import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import audio_io, phonemes, reference
from .curriculum import CURRICULUM_BY_ID, DrillItem, build_item, get_curriculum, is_canonical
from .phonemes import Recognition
from .pitch import PitchTrack, VoiceProfile, calibrate_voice_from_audio, extract_pitch_track
from .scorer import analyze_utterance

BENCH_VOICES: tuple[str, ...] = ("female", "male")
EVAL_VOICES: tuple[str, ...] = ("female", "male", "yunyang")
TRAIN_VOICES: tuple[str, ...] = ("xiaoyi", "yunjian", "yunxia")
EXTRA_TRAIN_VOICES: tuple[str, ...] = ("hsiaochen", "yunjhe", "hsiaoyu", "xiaobei")
ALL_VOICES: tuple[str, ...] = EVAL_VOICES + TRAIN_VOICES

VOICE_NAMES: dict[str, str] = {
    "female": "zh-CN-XiaoxiaoNeural",
    "male": "zh-CN-YunxiNeural",
    "yunyang": "zh-CN-YunyangNeural",
    "xiaoyi": "zh-CN-XiaoyiNeural",
    "yunjian": "zh-CN-YunjianNeural",
    "yunxia": "zh-CN-YunxiaNeural",
    "hsiaochen": "zh-TW-HsiaoChenNeural",
    "yunjhe": "zh-TW-YunJheNeural",
    "hsiaoyu": "zh-TW-HsiaoYuNeural",
    "xiaobei": "zh-CN-liaoning-XiaobeiNeural",
}

DEFAULT_RATE = "-12%"
DEFAULT_PITCH = "+0Hz"
TTS_CONCURRENCY = 6
TTS_ATTEMPTS = 3

SENTENCE_KINDS: tuple[str, ...] = ("sentence", "sentence-negative")

NEGATIVE_CASES: tuple[tuple[str, str], ...] = (
    ("single-ma4", "single-ma1"),
    ("single-ma3", "single-ma2"),
    ("single-ma1", "single-ma4"),
    ("single-ma2", "single-ma3"),
    ("single-mai4", "single-mai3"),
    ("single-mai3", "single-mai4"),
    ("single-shi4", "single-shi1"),
    ("single-shi2", "single-shi3"),
    ("sandhi-shuijiao-sleep", "sandhi-shuijiao-dumpling"),
    ("sandhi-shuijiao-dumpling", "sandhi-shuijiao-sleep"),
    ("pair-4-4", "pair-1-1"),
    ("pair-1-1", "pair-4-4"),
    ("pair-1-4", "pair-4-1"),
    ("pair-4-1", "pair-1-4"),
    ("pair-1-1", "pair-1-5"),
    ("pair-4-4", "pair-4-5"),
    ("pair-2-3", "pair-2-5"),
    ("pair-3-4", "pair-3-5"),
)

BENCH_SENTENCES: tuple[tuple[str, str, str], ...] = (
    ("xiangmai", "他想买一本书", "ta1 xiang3 mai3 yi1 ben3 shu1"),
    ("xiangsell", "他想卖一本书", "ta1 xiang3 mai4 yi1 ben3 shu1"),
    ("kanyufish", "小王正在看鱼", "xiao3 wang2 zheng4 zai4 kan4 yu2"),
    ("kanyurain", "小王正在看雨", "xiao3 wang2 zheng4 zai4 kan4 yu3"),
    ("kanshubook", "他们在门口看书", "ta1 men5 zai4 men2 kou3 kan4 shu1"),
    ("kanshutree", "他们在门口看树", "ta1 men5 zai4 men2 kou3 kan4 shu4"),
    ("chitang", "小孩子爱吃糖", "xiao3 hai2 zi5 ai4 chi1 tang2"),
    ("hetang", "小孩子爱喝汤", "xiao3 hai2 zi5 ai4 he1 tang1"),
    ("zuotianmai", "昨天我买了新书", "zuo2 tian1 wo3 mai3 le5 xin1 shu1"),
    ("zuotiansell", "昨天我卖了新书", "zuo2 tian1 wo3 mai4 le5 xin1 shu1"),
    ("buxiangqu", "我今天不想去", "wo3 jin1 tian1 bu4 xiang3 qu4"),
    ("buxiangchi", "我今天不想吃", "wo3 jin1 tian1 bu4 xiang3 chi1"),
    ("jintianlai", "他今天下午来", "ta1 jin1 tian1 xia4 wu3 lai2"),
    ("mingtianlai", "他明天下午来", "ta1 ming2 tian1 xia4 wu3 lai2"),
    ("buzaijia", "我爸爸不在家", "wo3 ba4 ba5 bu4 zai4 jia1"),
    ("buzaizhe", "我爸爸不在这", "wo3 ba4 ba5 bu4 zai4 zhe4"),
    ("hecha", "他喜欢喝茶", "ta1 xi3 huan5 he1 cha2"),
    ("hejiu", "他喜欢喝酒", "ta1 xi3 huan5 he1 jiu3"),
    ("dianying", "我昨天看了电影", "wo3 zuo2 tian1 kan4 le5 dian4 ying3"),
    ("dianshi", "我昨天看了电视", "wo3 zuo2 tian1 kan4 le5 dian4 shi4"),
    ("nimang", "你今天忙吗", "ni3 jin1 tian1 mang2 ma5"),
    ("qubeijing", "我们明天去北京", "wo3 men5 ming2 tian1 qu4 bei3 jing1"),
    ("butaigui", "这本书不太贵", "zhe4 ben3 shu1 bu4 tai4 gui4"),
    ("niunai", "他每天喝牛奶", "ta1 mei3 tian1 he1 niu2 nai3"),
    ("chifanlema", "你吃饭了吗", "ni3 chi1 fan4 le5 ma5"),
    ("huijia", "他很想回家", "ta1 hen3 xiang3 hui2 jia1"),
    ("zuoxia", "老师请我们坐下", "lao3 shi1 qing3 wo3 men5 zuo4 xia4"),
    ("xiayuma", "明天会下雨吗", "ming2 tian1 hui4 xia4 yu3 ma5"),
    ("shuire", "这里的水很热", "zhe4 li3 de5 shui3 hen3 re4"),
    ("zaishuoyici", "请你再说一次", "qing3 ni3 zai4 shuo1 yi1 ci4"),
    ("bunla", "我不喜欢吃辣", "wo3 bu4 xi3 huan5 chi1 la4"),
    ("xuexiba", "他一天学习八小时", "ta1 yi1 tian1 xue2 xi2 ba1 xiao3 shi2"),
    ("yaobuyao", "你要不要喝水", "ni3 yao4 bu4 yao4 he1 shui3"),
    ("zhoumo", "周末你去哪里", "zhou1 mo4 ni3 qu4 na3 li3"),
    ("tianqihao", "今天的天气很好", "jin1 tian1 de5 tian1 qi4 hen3 hao3"),
    ("hanyu", "我同学会说汉语", "wo3 tong2 xue2 hui4 shuo1 han4 yu3"),
    ("shangke", "他们去学校上课", "ta1 men5 qu4 xue2 xiao4 shang4 ke4"),
    ("weishenme", "你为什么不高兴", "ni3 wei4 shen2 me5 bu4 gao1 xing4"),
    ("shoujidian", "我的手机没有电", "wo3 de5 shou3 ji1 mei2 you3 dian4"),
    ("xiaoli", "小李昨天没有来", "xiao3 li3 zuo2 tian1 mei2 you3 lai2"),
    ("rencha", "请给他一杯热茶", "qing3 gei3 ta1 yi1 bei1 re4 cha2"),
    ("gongzuo", "他在北京工作", "ta1 zai4 bei3 jing1 gong1 zuo4"),
    ("yiqichi", "我们一起吃饭吧", "wo3 men5 yi1 qi3 chi1 fan4 ba5"),
    ("bushilaoshi", "他不是我的老师", "ta1 bu4 shi4 wo3 de5 lao3 shi1"),
    ("lengbuchu", "天气太冷了不想出门", "tian1 qi4 tai4 leng3 le5 bu4 xiang3 chu1 men2"),
    ("meimeishisui", "妹妹今年十岁了", "mei4 mei5 jin1 nian2 shi2 sui4 le5"),
)

SENTENCE_MINIMAL_PAIRS: tuple[tuple[str, str], ...] = (
    ("xiangmai", "xiangsell"),
    ("kanyufish", "kanyurain"),
    ("kanshubook", "kanshutree"),
    ("chitang", "hetang"),
    ("zuotianmai", "zuotiansell"),
    ("buxiangqu", "buxiangchi"),
    ("jintianlai", "mingtianlai"),
    ("buzaijia", "buzaizhe"),
    ("hecha", "hejiu"),
    ("dianying", "dianshi"),
)


def bench_item_id(slug: str) -> str:
    return f"bench-{slug}"


BENCH_ITEMS: dict[str, DrillItem] = {
    bench_item_id(slug): build_item(bench_item_id(slug), "bench", hanzi, pinyin, "")
    for slug, hanzi, pinyin in BENCH_SENTENCES
}


def item_by_id(item_id: str) -> DrillItem:
    item = BENCH_ITEMS.get(item_id) or CURRICULUM_BY_ID.get(item_id)
    if item is None:
        raise KeyError(f"unknown benchmark item {item_id!r}: use a curriculum id or bench-<slug> from BENCH_SENTENCES")
    return item


def pack_sentence_ids() -> list[str]:
    return [item.id for item in get_curriculum() if item.pack_id == "pack-sentences"]


def sentence_eval_ids() -> list[str]:
    return [bench_item_id(slug) for slug, _, _ in BENCH_SENTENCES] + pack_sentence_ids()


def sentence_negative_cases() -> list[tuple[str, str]]:
    cases: list[tuple[str, str]] = []
    for a, b in SENTENCE_MINIMAL_PAIRS:
        cases.append((bench_item_id(a), bench_item_id(b)))
        cases.append((bench_item_id(b), bench_item_id(a)))
    return cases


def split_of(voice: str) -> str:
    return "eval" if voice in EVAL_VOICES else "train"


def tts_cache_name(text: str, voice_key: str, rate: str = DEFAULT_RATE, pitch: str = DEFAULT_PITCH) -> str:
    voice = VOICE_NAMES[voice_key]
    payload = f"{text}|{voice}|{rate}" if pitch == DEFAULT_PITCH else f"{text}|{voice}|{rate}|{pitch}"
    return hashlib.sha1(payload.encode()).hexdigest()[:16] + f"_{voice_key}.wav"


async def _synthesize(text: str, voice: str, rate: str, pitch: str) -> bytes:
    import edge_tts

    audio = bytearray()
    communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate, pitch=pitch)
    async for chunk in communicate.stream():
        if chunk["type"] == "audio" and "data" in chunk:
            audio.extend(chunk["data"])
    if not audio:
        raise RuntimeError(f"edge-tts returned empty audio for {text!r} ({voice})")
    return bytes(audio)


async def bench_tts(text: str, voice_key: str, rate: str = DEFAULT_RATE, pitch: str = DEFAULT_PITCH) -> Path:
    wav_path = reference.TTS_CACHE_DIR / tts_cache_name(text, voice_key, rate, pitch)
    if wav_path.exists() and wav_path.stat().st_size > 1000:
        return wav_path
    last: Exception | None = None
    for attempt in range(TTS_ATTEMPTS):
        try:
            raw = await _synthesize(text, VOICE_NAMES[voice_key], rate, pitch)
            break
        except Exception as exc:
            last = exc
            await asyncio.sleep(1.0 + attempt)
    else:
        raise RuntimeError(f"edge-tts failed for {text!r} ({voice_key}): {last}")
    samples, sr = audio_io.decode_audio_to_wav_bytes(raw, highpass_hz=60)
    tmp_path = wav_path.with_name(f"{wav_path.stem}.{os.getpid()}.tmp.wav")
    audio_io.save_wav_file(tmp_path, samples, sr)
    os.replace(tmp_path, wav_path)
    return wav_path


@dataclass
class BenchRow:
    voice: str
    kind: str
    audio_id: str
    target_id: str
    produced: list[int]
    expected: list[int]
    detected: list[int]
    scores: list[int]
    overall: int
    audio_hanzi: str = ""
    target_hanzi: str = ""
    split: str = "eval"
    source: str = "word"
    anchored: bool = False
    syllables: list[dict[str, Any]] = field(default_factory=list, repr=False)
    raw: list[int] = field(default_factory=list)
    unsure: list[bool] = field(default_factory=list)
    confidence: list[float] = field(default_factory=list)

    @property
    def guess(self) -> list[int]:
        return self.raw or self.detected

    @property
    def checked(self) -> list[int]:
        if self.kind in ("positive", "sentence"):
            return list(range(len(self.expected)))
        return [
            i
            for i, (p, e) in enumerate(zip(self.produced, self.expected, strict=True))
            if p != e and not (e == 5 and i > 0 and self.produced[i - 1] != self.expected[i - 1])
        ]

    @property
    def hits(self) -> int:
        return self._hits(self.checked)

    @property
    def covered(self) -> list[int]:
        return [i for i in self.checked if not (self.unsure and self.unsure[i])]

    @property
    def covered_hits(self) -> int:
        return self._hits(self.covered)

    def _hits(self, positions: list[int]) -> int:
        guess = self.guess
        if self.kind in ("positive", "sentence"):
            return sum(guess[i] == self.expected[i] for i in positions)
        return sum(guess[i] != self.expected[i] for i in positions)

    @property
    def passed(self) -> bool:
        return self.hits == len(self.checked)


@dataclass
class BenchSummary:
    voice: str
    kind: str
    rows: int
    syllables: int
    hits: int
    mean_score: float
    covered: int = 0
    covered_hits: int = 0

    @property
    def accuracy(self) -> float:
        return self.hits / self.syllables if self.syllables else 0.0

    @property
    def coverage(self) -> float:
        return self.covered / self.syllables if self.syllables else 0.0

    @property
    def covered_accuracy(self) -> float:
        return self.covered_hits / self.covered if self.covered else 0.0


ClipKey = tuple[str, str, str, str]


class TrackCache:
    def __init__(self) -> None:
        self.clips: dict[ClipKey, tuple[np.ndarray, int]] = {}
        self.tracks: dict[ClipKey, PitchTrack] = {}
        self.profiles: dict[str, VoiceProfile] = {}
        self.recognitions: dict[ClipKey, Recognition | None] = {}
        self.asr_ready: bool | None = None

    async def prefetch(self, clips: Iterable[ClipKey]) -> None:
        wanted = sorted({key for key in clips if key not in self.clips})
        gate = asyncio.Semaphore(TTS_CONCURRENCY)

        async def fetch(key: ClipKey) -> None:
            text, voice, rate, pitch = key
            async with gate:
                path = await bench_tts(text, voice, rate, pitch)
            self.clips[key] = audio_io.load_wav_file(path)

        await asyncio.gather(*(fetch(key) for key in wanted))

    async def clip(
        self, text: str, voice: str, rate: str = DEFAULT_RATE, pitch: str = DEFAULT_PITCH
    ) -> tuple[np.ndarray, int]:
        key = (text, voice, rate, pitch)
        if key not in self.clips:
            await self.prefetch([key])
        return self.clips[key]

    async def profile(self, voice: str) -> VoiceProfile:
        if voice not in self.profiles:
            samples, sr = await self.clip(reference.CALIBRATION_TEXT, voice)
            self.profiles[voice] = await asyncio.to_thread(calibrate_voice_from_audio, samples, sr)
        return self.profiles[voice]

    async def track(self, text: str, voice: str, rate: str = DEFAULT_RATE, pitch: str = DEFAULT_PITCH) -> PitchTrack:
        key = (text, voice, rate, pitch)
        if key not in self.tracks:
            profile = await self.profile(voice)
            samples, sr = await self.clip(text, voice, rate, pitch)
            self.tracks[key] = extract_pitch_track(samples, sr, profile)
        return self.tracks[key]

    async def recognition(
        self, text: str, voice: str, rate: str = DEFAULT_RATE, pitch: str = DEFAULT_PITCH
    ) -> Recognition | None:
        key = (text, voice, rate, pitch)
        if key not in self.recognitions:
            if self.asr_ready is None:
                self.asr_ready = await asyncio.to_thread(phonemes.warm_up, False)
            if not self.asr_ready:
                self.recognitions[key] = None
            else:
                samples, sr = await self.clip(text, voice, rate, pitch)
                self.recognitions[key] = await asyncio.to_thread(phonemes.recognize, samples, sr)
        return self.recognitions[key]


async def _evaluate(
    cache: TrackCache,
    voice: str,
    kind: str,
    audio_id: str,
    target_id: str,
    source: str = "word",
    use_asr: bool = False,
) -> BenchRow:
    audio_item = item_by_id(audio_id)
    target = item_by_id(target_id)
    track = await cache.track(audio_item.hanzi, voice)
    profile = await cache.profile(voice)
    recognition = await cache.recognition(audio_item.hanzi, voice) if use_asr else None
    anchored = phonemes.check_sounds(target, recognition).anchors is not None if use_asr else False
    result = analyze_utterance(track, target, profile, recognition)
    syllables = result["syllables"]
    return BenchRow(
        voice=voice,
        kind=kind,
        audio_id=audio_id,
        target_id=target_id,
        produced=list(audio_item.spoken_tones),
        expected=list(target.spoken_tones),
        detected=[s["detected_tone"] for s in syllables],
        scores=[s["score"] for s in syllables],
        overall=int(result["overall_score"]),
        audio_hanzi=audio_item.hanzi,
        target_hanzi=target.hanzi,
        split=split_of(voice),
        source=source,
        anchored=anchored,
        syllables=syllables,
        raw=[s.get("best_guess", s["detected_tone"]) for s in syllables],
        unsure=[bool(s.get("unsure")) for s in syllables],
        confidence=[1.0 if s.get("confidence") is None else float(s["confidence"]) for s in syllables],
    )


def matrix_cases() -> list[tuple[str, str]]:
    pairs = [item for item in get_curriculum() if item.category == "pair" and is_canonical(item)]
    return [(a.id, b.id) for a in pairs for b in pairs if a.spoken_tones != b.spoken_tones]


def _source_of(item_id: str) -> str:
    if item_id in BENCH_ITEMS:
        return "bench"
    return "pack" if item_id.startswith("pack-") else "word"


async def run_benchmark_async(
    voices: Sequence[str] = BENCH_VOICES,
    positives: Iterable[str] | None = None,
    negatives: Iterable[tuple[str, str]] = NEGATIVE_CASES,
    matrix: bool = False,
    cache: TrackCache | None = None,
    words: bool = True,
    sentences: bool = False,
    sentence_negatives: bool = False,
) -> list[BenchRow]:
    cache = cache or TrackCache()
    positive_ids = (
        list(positives) if positives is not None else [item.id for item in get_curriculum() if is_canonical(item)]
    )
    negative_cases = list(negatives)
    matrix_pairs = matrix_cases() if (words and matrix) else []
    sentence_ids = sentence_eval_ids() if sentences else []
    sentence_neg = sentence_negative_cases() if sentence_negatives else []

    texts: set[str] = {reference.CALIBRATION_TEXT}
    if words:
        texts.update(item_by_id(i).hanzi for i in positive_ids)
        texts.update(item_by_id(a).hanzi for a, _ in negative_cases)
        texts.update(item_by_id(a).hanzi for a, _ in matrix_pairs)
    texts.update(item_by_id(i).hanzi for i in sentence_ids)
    texts.update(item_by_id(a).hanzi for a, _ in sentence_neg)
    await cache.prefetch((text, voice, DEFAULT_RATE, DEFAULT_PITCH) for voice in voices for text in texts)

    rows: list[BenchRow] = []
    for voice in voices:
        if words:
            for item_id in positive_ids:
                rows.append(await _evaluate(cache, voice, "positive", item_id, item_id))
            for audio_id, target_id in negative_cases:
                rows.append(await _evaluate(cache, voice, "negative", audio_id, target_id))
            for audio_id, target_id in matrix_pairs:
                rows.append(await _evaluate(cache, voice, "matrix", audio_id, target_id))
        for item_id in sentence_ids:
            rows.append(await _evaluate(cache, voice, "sentence", item_id, item_id, _source_of(item_id), True))
        for audio_id, target_id in sentence_neg:
            rows.append(await _evaluate(cache, voice, "sentence-negative", audio_id, target_id, "bench", True))
    return rows


def run_benchmark(
    voices: Sequence[str] = BENCH_VOICES,
    positives: Iterable[str] | None = None,
    negatives: Iterable[tuple[str, str]] = NEGATIVE_CASES,
    matrix: bool = False,
    words: bool = True,
    sentences: bool = False,
    sentence_negatives: bool = False,
) -> list[BenchRow]:
    return asyncio.run(
        run_benchmark_async(
            voices,
            positives,
            negatives,
            matrix,
            words=words,
            sentences=sentences,
            sentence_negatives=sentence_negatives,
        )
    )


def summarize(rows: Sequence[BenchRow]) -> list[BenchSummary]:
    groups: dict[tuple[str, str], list[BenchRow]] = {}
    for row in rows:
        groups.setdefault((row.voice, row.kind), []).append(row)
        groups.setdefault(("all", row.kind), []).append(row)
    summaries: list[BenchSummary] = []
    for (voice, kind), group in groups.items():
        checked = [(row, i) for row in group for i in row.checked]
        summaries.append(
            BenchSummary(
                voice=voice,
                kind=kind,
                rows=len(group),
                syllables=len(checked),
                hits=sum(row.hits for row in group),
                mean_score=sum(row.scores[i] for row, i in checked) / max(1, len(checked)),
                covered=sum(len(row.covered) for row in group),
                covered_hits=sum(row.covered_hits for row in group),
            )
        )
    return summaries


def split_macro(rows: Sequence[BenchRow]) -> dict[tuple[str, str], float]:
    per_voice = {(s.voice, s.kind): s.accuracy for s in summarize(rows) if s.voice != "all"}
    split_by_voice = {row.voice: row.split for row in rows}
    grouped: dict[tuple[str, str], list[float]] = {}
    for (voice, kind), accuracy in per_voice.items():
        grouped.setdefault((split_by_voice[voice], kind), []).append(accuracy)
    return {key: sum(values) / len(values) for key, values in grouped.items()}


def confusion(rows: Sequence[BenchRow], kind: str = "sentence", split: str | None = None) -> dict[tuple[int, int], int]:
    counts: dict[tuple[int, int], int] = {}
    for row in rows:
        if row.kind != kind or (split is not None and row.split != split):
            continue
        for i in row.checked:
            key = (row.expected[i], row.guess[i])
            counts[key] = counts.get(key, 0) + 1
    return counts


def tone_accuracy(
    rows: Sequence[BenchRow], kind: str = "sentence", split: str | None = None
) -> dict[int, tuple[int, int]]:
    result: dict[int, tuple[int, int]] = {}
    for (expected, detected), count in confusion(rows, kind, split).items():
        hits, total = result.get(expected, (0, 0))
        result[expected] = (hits + (count if expected == detected else 0), total + count)
    return result


def real_rows(clips: Sequence[Any], items: dict[str, DrillItem], genders: dict[str, str]) -> list[BenchRow]:
    from .real_corpus import expand

    rows: list[BenchRow] = []
    for clip in clips:
        item = items.get(clip.utt_id)
        if item is None:
            continue
        anchored = phonemes.check_sounds(item, clip.recognition).anchors is not None
        result = analyze_utterance(expand(clip.track), item, clip.profile, clip.recognition)
        syllables = result["syllables"]
        suffix = "" if clip.clean else "-aug"
        rows.append(
            BenchRow(
                voice=f"a3-{genders.get(clip.speaker, 'unknown')}{suffix}",
                kind="sentence",
                audio_id=clip.utt_id,
                target_id=clip.utt_id,
                produced=list(item.spoken_tones),
                expected=list(item.spoken_tones),
                detected=[s["detected_tone"] for s in syllables],
                scores=[s["score"] for s in syllables],
                overall=int(result["overall_score"]),
                audio_hanzi=item.hanzi,
                target_hanzi=item.hanzi,
                split=f"real{suffix}",
                source="aishell3",
                anchored=anchored,
                syllables=syllables,
                raw=[s.get("best_guess", s["detected_tone"]) for s in syllables],
                unsure=[bool(s.get("unsure")) for s in syllables],
                confidence=[1.0 if s.get("confidence") is None else float(s["confidence"]) for s in syllables],
            )
        )
    return rows
