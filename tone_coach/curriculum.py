from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

TONE_NAMES = {
    1: "Tone 1 (High Flat · 55)",
    2: "Tone 2 (Rising · 35)",
    3: "Tone 3 (Low / Dipping · 214)",
    4: "Tone 4 (Sharp Falling · 51)",
    5: "Neutral Tone (Short / Light)",
}

TONE_SHORT = {
    1: "T1 ˉ",
    2: "T2 ˊ",
    3: "T3 ˇ",
    4: "T4 ˋ",
    5: "T5 ·",
}

TONE_MARKS = {
    "a": ["ā", "á", "ǎ", "à", "a"],
    "e": ["ē", "é", "ě", "è", "e"],
    "i": ["ī", "í", "ǐ", "ì", "i"],
    "o": ["ō", "ó", "ǒ", "ò", "o"],
    "u": ["ū", "ú", "ǔ", "ù", "u"],
    "v": ["ǖ", "ǘ", "ǚ", "ǜ", "ü"],
    "ü": ["ǖ", "ǘ", "ǚ", "ǜ", "ü"],
}


def numbered_to_marked(syllable: str) -> str:
    m = re.match(r"^([a-zA-ZüÜvV]+)([1-5])?$", syllable.strip())
    if not m:
        return syllable
    base = m.group(1).lower().replace("v", "ü")
    tone = int(m.group(2)) if m.group(2) else 5
    if tone == 5:
        return base

    if "a" in base:
        return base.replace("a", TONE_MARKS["a"][tone - 1], 1)
    if "e" in base:
        return base.replace("e", TONE_MARKS["e"][tone - 1], 1)
    if "ou" in base:
        return base.replace("o", TONE_MARKS["o"][tone - 1], 1)
    for idx in range(len(base) - 1, -1, -1):
        ch = base[idx]
        if ch in TONE_MARKS:
            return base[:idx] + TONE_MARKS[ch][tone - 1] + base[idx + 1 :]
    return base


def parse_numbered_pinyin(text: str) -> tuple[list[str], list[int]]:
    tokens = re.findall(r"[a-zA-ZüÜvV]+[1-5]?", text.strip())
    bases: list[str] = []
    tones: list[int] = []
    for tok in tokens:
        m = re.match(r"^([a-zA-ZüÜvV]+)([1-5])?$", tok)
        if not m:
            continue
        bases.append(m.group(1).lower().replace("v", "ü"))
        tones.append(int(m.group(2)) if m.group(2) else 5)
    return bases, tones


@dataclass
class SyllableSpec:
    hanzi: str
    pinyin_base: str
    lexical_tone: int
    spoken_tone: int
    pinyin_lexical: str
    pinyin_spoken: str
    tone_variant: str
    sandhi_note: str | None = None


@dataclass
class DrillItem:
    id: str
    category: str
    hanzi: str
    pinyin_numbered: str
    english: str
    lexical_tones: list[int]
    spoken_tones: list[int] = field(default_factory=list)
    syllables: list[SyllableSpec] = field(default_factory=list)
    pair_key: str | None = None
    tip: str = ""
    sandhi_notes: list[str] = field(default_factory=list)
    pack_id: str | None = None
    pair_rank: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DuelSpec:
    id: str
    title: str
    note: str
    item_a_id: str
    item_b_id: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PackSpec:
    id: str
    title: str
    description: str
    item_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["item_ids"] = list(self.item_ids)
        return data


CANONICAL_CATEGORIES = frozenset({"single", "pair", "sandhi"})


def _syllable_chars(hanzi: str, bases: list[str]) -> tuple[list[str], bool]:
    chars = list(hanzi.replace(" ", ""))
    n = len(bases)
    if len(chars) == n:
        return chars, True
    grouped: list[str] = []
    for ch in chars:
        owner = len(grouped) - 1
        if ch == "儿" and 0 <= owner < n and bases[owner].endswith("r") and bases[owner] != "er":
            grouped[owner] += ch
        else:
            grouped.append(ch)
    if len(grouped) == n:
        return grouped, True
    return ([hanzi] + [""] * (n - 1) if n > 0 else []), False


def apply_tone_sandhi(
    hanzi: str,
    pinyin_numbered: str,
) -> tuple[list[int], list[int], list[SyllableSpec], list[str]]:
    bases, lex_tones = parse_numbered_pinyin(pinyin_numbered)
    n = len(bases)
    chars, aligned = _syllable_chars(hanzi, bases)

    spoken = list(lex_tones)
    notes: list[str] = []
    per_syl_note: list[str | None] = [None] * n

    for i in range(n - 1):
        is_bu = chars[i] == "不" if aligned else bases[i] == "bu"
        if is_bu and lex_tones[i] == 4 and lex_tones[i + 1] == 4:
            spoken[i] = 2
            msg = f"不 (bù) changes to Tone 2 (bú) before Tone 4 ({numbered_to_marked(bases[i+1] + str(lex_tones[i+1]))})."
            notes.append(msg)
            per_syl_note[i] = "Sandhi: bù → bú (before T4)"

    for i in range(n - 1):
        is_yi = chars[i] == "一" and not (i > 0 and chars[i - 1] == "第") if aligned else bases[i] == "yi" and i == 0
        if is_yi and lex_tones[i] == 1:
            nxt = lex_tones[i + 1]
            if nxt == 4:
                spoken[i] = 2
                msg = "一 (yī) changes to Tone 2 (yí) before Tone 4."
                notes.append(msg)
                per_syl_note[i] = "Sandhi: yī → yí (before T4)"
            elif nxt in (1, 2, 3):
                spoken[i] = 4
                msg = f"一 (yī) changes to Tone 4 (yì) before Tone {nxt}."
                notes.append(msg)
                per_syl_note[i] = f"Sandhi: yī → yì (before T{nxt})"

    if n == 2 and spoken[0] == 3 and spoken[1] == 3:
        spoken[0] = 2
        msg = (
            f"Two Tone 3 syllables in a row: the first ({numbered_to_marked(bases[0]+'3')}) "
            f"is pronounced as Tone 2 ({numbered_to_marked(bases[0]+'2')})."
        )
        notes.append(msg)
        per_syl_note[0] = "Sandhi: T3+T3 → T2+T3"
    elif n >= 3:
        for i in range(n - 1):
            if spoken[i] == 3 and spoken[i + 1] == 3:
                spoken[i] = 2
                msg = (
                    f"Tone 3 sandhi: {numbered_to_marked(bases[i]+'3')} becomes Tone 2 "
                    f"({numbered_to_marked(bases[i]+'2')}) before another Tone 3."
                )
                notes.append(msg)
                per_syl_note[i] = "Sandhi: T3 → T2 (before T3)"

    specs: list[SyllableSpec] = []
    for i in range(n):
        lt = lex_tones[i]
        st = spoken[i]
        if st == 5:
            variant = "neutral"
        elif lt == 3 and st == 2:
            variant = "sandhi_t2"
        elif st == 3:
            if i < n - 1 and spoken[i + 1] in (1, 2, 4, 5):
                variant = "half3"
                if per_syl_note[i] is None:
                    per_syl_note[i] = "Half-3rd (low 21, no rise needed)"
            else:
                variant = "full3"
        else:
            variant = "canonical"

        specs.append(
            SyllableSpec(
                hanzi=chars[i] if i < len(chars) else "",
                pinyin_base=bases[i],
                lexical_tone=lt,
                spoken_tone=st,
                pinyin_lexical=numbered_to_marked(f"{bases[i]}{lt}"),
                pinyin_spoken=numbered_to_marked(f"{bases[i]}{st}"),
                tone_variant=variant,
                sandhi_note=per_syl_note[i],
            )
        )

    return lex_tones, spoken, specs, notes


def build_item(
    item_id: str,
    category: str,
    hanzi: str,
    pinyin_numbered: str,
    english: str,
    pair_key: str | None = None,
    tip: str = "",
    pack_id: str | None = None,
    pair_rank: int | None = None,
) -> DrillItem:
    lex, spoken, specs, notes = apply_tone_sandhi(hanzi, pinyin_numbered)
    return DrillItem(
        id=item_id,
        category=category,
        hanzi=hanzi,
        pinyin_numbered=pinyin_numbered,
        english=english,
        lexical_tones=lex,
        spoken_tones=spoken,
        syllables=specs,
        pair_key=pair_key,
        tip=tip,
        sandhi_notes=notes,
        pack_id=pack_id,
        pair_rank=pair_rank,
    )


def get_curriculum() -> list[DrillItem]:
    items: list[DrillItem] = [
        build_item("single-ma1", "single", "妈", "ma1", "mother", tip="Keep pitch high and steady like singing a sustained high note (5→5)."),
        build_item("single-ma2", "single", "麻", "ma2", "hemp / numb", tip="Start mid-level and rise smoothly to the top—like asking 'huh?' (3→5)."),
        build_item("single-ma3", "single", "马", "ma3", "horse", tip="Drop low into the bottom of your voice (2→1→4). Low pitch matters more than the final rise."),
        build_item("single-ma4", "single", "骂", "ma4", "to scold", tip="Start at the very top of your range and drop sharply and quickly (5→1)."),
        build_item("single-shi1", "single", "诗", "shi1", "poem", tip="High and completely flat."),
        build_item("single-shi2", "single", "十", "shi2", "ten", tip="Crisp rise from middle to top."),
        build_item("single-shi3", "single", "史", "shi3", "history", tip="Low dipping tone; keep it relaxed and deep."),
        build_item("single-shi4", "single", "是", "shi4", "to be", tip="Sharp authoritative drop from high to low."),
        build_item("single-mai3", "single", "买", "mai3", "to buy", tip="Classic pair with 卖 (mài): stay low at the bottom of your range."),
        build_item("single-mai4", "single", "卖", "mai4", "to sell", tip="Classic pair with 买 (mǎi): launch high and drop fast!"),

        build_item("pair-1-1", "pair", "咖啡", "ka1 fei1", "coffee", pair_key="1-1", pair_rank=0, tip="Hold both syllables equally high and flat—don't let the second syllable droop."),
        build_item("pair-1-2", "pair", "中国", "zhong1 guo2", "China", pair_key="1-2", pair_rank=0, tip="Start high and flat on zhōng, dip slightly to mid, then rise back up on guó."),
        build_item("pair-1-3", "pair", "开始", "kai1 shi3", "to begin", pair_key="1-3", pair_rank=0, tip="High plateau on kāi, then drop all the way down to the basement on shǐ."),
        build_item("pair-1-4", "pair", "高兴", "gao1 xing4", "happy", pair_key="1-4", pair_rank=0, tip="Stay high on gāo, then launch off that same high pitch and plunge down on xìng."),
        build_item("pair-1-5", "pair", "妈妈", "ma1 ma5", "mom", pair_key="1-5", pair_rank=0, tip="High steady mā followed by a very short, light, lower-pitched ma."),

        build_item("pair-2-1", "pair", "明天", "ming2 tian1", "tomorrow", pair_key="2-1", pair_rank=0, tip="Climb up on míng and smoothly glide straight into the high flat tiān."),
        build_item("pair-2-2", "pair", "学习", "xue2 xi2", "to study", pair_key="2-2", pair_rank=0, tip="Two distinct rises: reset back down to mid before rising again on xí."),
        build_item("pair-2-3", "pair", "没有", "mei2 you3", "don't have", pair_key="2-3", pair_rank=0, tip="Climb high on méi, then drop sharply down into a low yǒu."),
        build_item("pair-2-4", "pair", "文化", "wen2 hua4", "culture", pair_key="2-4", pair_rank=0, tip="Rise smoothly on wén up to the top, then plunge straight down on huà."),
        build_item("pair-2-5", "pair", "爷爷", "ye2 ye5", "grandpa", pair_key="2-5", pair_rank=0, tip="Rise cleanly on yé, then drop into a short, soft, mid-low ye."),

        build_item("pair-3-1", "pair", "老师", "lao3 shi1", "teacher", pair_key="3-1", pair_rank=0, tip="Use a HALF-3rd tone on lǎo (just stay low, don't bounce up!), then jump straight up to high shī."),
        build_item("pair-3-2", "pair", "旅行", "lv3 xing2", "to travel", pair_key="3-2", pair_rank=0, tip="Stay low on lǚ (half-3rd), then climb smoothly up on xíng."),
        build_item("pair-3-3", "pair", "你好", "ni3 hao3", "hello", pair_key="3-3", pair_rank=0, tip="Tone Sandhi! Pronounce nǐ as rising Tone 2 (ní), then drop into low hǎo."),
        build_item("pair-3-4", "pair", "米饭", "mi3 fan4", "cooked rice", pair_key="3-4", pair_rank=0, tip="Keep mǐ low (half-3rd), then jump high and drop sharply on fàn."),
        build_item("pair-3-5", "pair", "我们", "wo3 men5", "we / us", pair_key="3-5", pair_rank=0, tip="Low half-3rd on wǒ, followed by a short, light men that actually sits slightly higher (mid-pitch)!"),

        build_item("pair-4-1", "pair", "面包", "mian4 bao1", "bread", pair_key="4-1", pair_rank=0, tip="Sharp drop on miàn, then jump back up to hold a high flat bāo."),
        build_item("pair-4-2", "pair", "问题", "wen4 ti2", "question / problem", pair_key="4-2", pair_rank=0, tip="Drop on wèn, then bounce cleanly back up on tí."),
        build_item("pair-4-3", "pair", "电脑", "dian4 nao3", "computer", pair_key="4-3", pair_rank=0, tip="Start high and plunge on diàn, then settle even lower into nǎo."),
        build_item("pair-4-4", "pair", "再见", "zai4 jian4", "goodbye", pair_key="4-4", pair_rank=0, tip="Two rapid drops! Reset your pitch high between zài and jiàn so both fall crisply."),
        build_item("pair-4-5", "pair", "爸爸", "ba4 ba5", "dad", pair_key="4-5", pair_rank=0, tip="Crisp falling bà followed by a short, light, low ba."),

        build_item("sandhi-henhao", "sandhi", "很好", "hen3 hao3", "very good", tip="3+3 Sandhi: hěn becomes rising hén before hǎo."),
        build_item("sandhi-budui", "sandhi", "不对", "bu4 dui4", "incorrect", tip="不 Sandhi: bù turns into rising bú before Tone 4 duì."),
        build_item("sandhi-yige", "sandhi", "一个", "yi1 ge4", "one (measure)", tip="一 Sandhi: yī turns into rising yí before Tone 4 gè."),
        build_item("sandhi-yiqi", "sandhi", "一起", "yi1 qi3", "together", tip="一 Sandhi: yī turns into falling yì before Tone 3 qǐ."),
        build_item("sandhi-shuijiao-dumpling", "sandhi", "水饺", "shui3 jiao3", "dumplings", tip="Contrast with 睡觉 (shuì jiào = sleep)! 3+3 sandhi makes this sound like shuí jiǎo."),
        build_item("sandhi-shuijiao-sleep", "sandhi", "睡觉", "shui4 jiao4", "to sleep", tip="Contrast with 水饺 (shuǐ jiǎo = dumplings)! Both syllables drop sharply from high to low."),
        build_item("sandhi-woxiangmai", "sandhi", "我想买", "wo3 xiang3 mai3", "I want to buy", tip="Triple Tone 3! Standard grouping turns the first two into Tone 2 (wó xiáng mǎi)."),
    ]

    items.extend(_pair_extras())
    items.extend(_pack_items())
    items.extend(_duel_items())

    return items


PAIR_TIP_TEMPLATES: dict[str, str] = {
    "1-1": "Hold {a} and {b} equally high and flat; keep the second from drooping.",
    "1-2": "Stay high on {a}, then rise smoothly on {b}.",
    "1-3": "Stay high on {a}, then drop into the basement on {b}.",
    "1-4": "Stay high on {a}, then plunge sharply on {b}.",
    "1-5": "Hold {a} high and flat, then a short, light, lower second syllable.",
    "2-1": "Rise on {a}, then glide into a high flat {b}.",
    "2-2": "Two separate rises: reset to mid before rising again on {b}.",
    "2-3": "Rise on {a}, then drop low on {b}.",
    "2-4": "Rise on {a} to the top, then fall sharply on {b}.",
    "2-5": "Rise cleanly on {a}, then a short, soft, mid-low second syllable.",
    "3-1": "Half-3rd on {a} (stay low, no bounce), then jump up to a high flat {b}.",
    "3-2": "Half-3rd on {a} (stay low), then climb smoothly on {b}.",
    "3-3": "Sandhi: {a} becomes rising Tone 2, then {b} dips low.",
    "3-4": "Half-3rd on {a}, then jump high and drop sharply on {b}.",
    "3-5": "Half-3rd on {a}, then a short, light, slightly higher second syllable.",
    "4-1": "Sharp drop on {a}, then jump back up to a high flat {b}.",
    "4-2": "Drop on {a}, then bounce back up with a rise on {b}.",
    "4-3": "Drop on {a}, then settle even lower into {b}.",
    "4-4": "Two rapid drops: reset your pitch high between {a} and {b}.",
    "4-5": "Crisp fall on {a}, then a short, light, low second syllable.",
}

PAIR_EXTRA_WORDS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "1-1": (("飞机", "fei1 ji1", "airplane"), ("今天", "jin1 tian1", "today"), ("星期", "xing1 qi1", "week"), ("医生", "yi1 sheng1", "doctor")),
    "1-2": (("今年", "jin1 nian2", "this year"), ("新闻", "xin1 wen2", "news"), ("公园", "gong1 yuan2", "park"), ("欢迎", "huan1 ying2", "welcome")),
    "1-3": (("身体", "shen1 ti3", "body"), ("机场", "ji1 chang3", "airport"), ("铅笔", "qian1 bi3", "pencil"), ("喝水", "he1 shui3", "to drink water")),
    "1-4": (("音乐", "yin1 yue4", "music"), ("生日", "sheng1 ri4", "birthday"), ("医院", "yi1 yuan4", "hospital"), ("商店", "shang1 dian4", "shop")),
    "1-5": (("哥哥", "ge1 ge5", "older brother"), ("东西", "dong1 xi5", "thing"), ("桌子", "zhuo1 zi5", "table"), ("衣服", "yi1 fu5", "clothes")),
    "2-1": (("昨天", "zuo2 tian1", "yesterday"), ("房间", "fang2 jian1", "room"), ("回家", "hui2 jia1", "to go home"), ("时间", "shi2 jian1", "time")),
    "2-2": (("同学", "tong2 xue2", "classmate"), ("银行", "yin2 hang2", "bank"), ("回答", "hui2 da2", "to answer"), ("食堂", "shi2 tang2", "canteen")),
    "2-3": (("牛奶", "niu2 nai3", "milk"), ("啤酒", "pi2 jiu3", "beer"), ("如果", "ru2 guo3", "if"), ("游泳", "you2 yong3", "to swim")),
    "2-4": (("学校", "xue2 xiao4", "school"), ("同事", "tong2 shi4", "coworker"), ("节目", "jie2 mu4", "program / show"), ("迟到", "chi2 dao4", "to be late")),
    "2-5": (("名字", "ming2 zi5", "name"), ("朋友", "peng2 you5", "friend"), ("孩子", "hai2 zi5", "child"), ("什么", "shen2 me5", "what")),
    "3-1": (("手机", "shou3 ji1", "mobile phone"), ("每天", "mei3 tian1", "every day"), ("好吃", "hao3 chi1", "delicious"), ("北京", "bei3 jing1", "Beijing")),
    "3-2": (("小时", "xiao3 shi2", "hour"), ("女儿", "nv3 er2", "daughter"), ("起床", "qi3 chuang2", "to get up"), ("水平", "shui3 ping2", "level / standard")),
    "3-3": (("水果", "shui3 guo3", "fruit"), ("可以", "ke3 yi3", "can / may"), ("所以", "suo3 yi3", "therefore"), ("手表", "shou3 biao3", "wristwatch")),
    "3-4": (("考试", "kao3 shi4", "exam"), ("比赛", "bi3 sai4", "match / competition"), ("跑步", "pao3 bu4", "to jog"), ("礼物", "li3 wu4", "gift")),
    "3-5": (("姐姐", "jie3 jie5", "older sister"), ("奶奶", "nai3 nai5", "grandma"), ("喜欢", "xi3 huan5", "to like"), ("椅子", "yi3 zi5", "chair")),
    "4-1": (("大家", "da4 jia1", "everyone"), ("汽车", "qi4 che1", "car"), ("唱歌", "chang4 ge1", "to sing"), ("后天", "hou4 tian1", "day after tomorrow")),
    "4-2": (("大学", "da4 xue2", "university"), ("复习", "fu4 xi2", "to review"), ("特别", "te4 bie2", "especially"), ("上学", "shang4 xue2", "to go to school")),
    "4-3": (("汉语", "han4 yu3", "Chinese language"), ("报纸", "bao4 zhi3", "newspaper"), ("下雨", "xia4 yu3", "to rain"), ("跳舞", "tiao4 wu3", "to dance")),
    "4-4": (("电视", "dian4 shi4", "television"), ("运动", "yun4 dong4", "exercise"), ("现在", "xian4 zai4", "now"), ("上课", "shang4 ke4", "to attend class")),
    "4-5": (("弟弟", "di4 di5", "younger brother"), ("妹妹", "mei4 mei5", "younger sister"), ("谢谢", "xie4 xie5", "thank you"), ("认识", "ren4 shi5", "to know (someone)")),
}


def _pair_extras() -> list[DrillItem]:
    extras: list[DrillItem] = []
    for key, words in PAIR_EXTRA_WORDS.items():
        for rank, (hanzi, pinyin, english) in enumerate(words, start=1):
            bases, tones = parse_numbered_pinyin(pinyin)
            marked = [numbered_to_marked(f"{b}{t}") for b, t in zip(bases, tones, strict=True)]
            extras.append(
                build_item(
                    f"pair-{key}-{'abcde'[rank]}",
                    "pair",
                    hanzi,
                    pinyin,
                    english,
                    pair_key=key,
                    tip=PAIR_TIP_TEMPLATES[key].format(a=marked[0], b=marked[1]),
                    pair_rank=rank,
                )
            )
    return extras


PACK_PHRASES: tuple[tuple[str, str, str, str, str, str], ...] = (
    ("pack-essentials", "meiguanxi", "没关系", "mei2 guan1 xi5", "it's okay / no problem", "Rise on méi, hold guān high, then a light neutral xi."),
    ("pack-essentials", "duibuqi", "对不起", "dui4 bu5 qi3", "sorry", "Sharp fall on duì, a light neutral bu, then settle low on qǐ."),
    ("pack-essentials", "bukeqi", "不客气", "bu4 ke4 qi5", "you're welcome", "Both bù and kè fall; the final qi stays short and light."),
    ("pack-essentials", "meiwenti", "没问题", "mei2 wen4 ti2", "no problem", "Rise, fall, rise: reset your pitch cleanly on each syllable."),
    ("pack-essentials", "xiexieni", "谢谢你", "xie4 xie5 ni3", "thank you (to you)", "Fall on xiè, a light neutral xie, then land low on nǐ."),
    ("pack-essentials", "buzhidao", "不知道", "bu4 zhi1 dao4", "I don't know", "Fall on bù, stay high and flat on zhī, then fall on dào."),
    ("pack-essentials", "tingbudong", "听不懂", "ting1 bu5 dong3", "I can't understand (by listening)", "High flat tīng, a light neutral bu, then a low dǒng."),
    ("pack-essentials", "manyidian", "慢一点", "man4 yi1 dian3", "a bit slower", "Fall on màn, yī turns into falling yì before diǎn, then end low on diǎn."),
    ("pack-food", "duoshaoqian", "多少钱", "duo1 shao5 qian2", "how much?", "High flat duō, a light neutral shao, then rise on qián."),
    ("pack-food", "taiguile", "太贵了", "tai4 gui4 le5", "too expensive", "Two sharp falls, then a short, light le."),
    ("pack-food", "bingkafei", "冰咖啡", "bing1 ka1 fei1", "iced coffee", "Three high flat syllables; keep all of them level."),
    ("pack-food", "laiyibei", "来一杯", "lai2 yi1 bei1", "a cup, please", "Rise on lái, then yī becomes falling yì before the high flat bēi."),
    ("pack-food", "henhaochi", "很好吃", "hen3 hao3 chi1", "very tasty", "Sandhi: hěn rises to hén, hǎo stays low, then a high flat chī."),
    ("pack-food", "maidanba", "买单吧", "mai3 dan1 ba5", "check, please", "Low mǎi, jump to a high flat dān, then a light neutral ba."),
    ("pack-food", "buyaola", "不要辣", "bu4 yao4 la4", "not spicy", "Sandhi: bù rises to bú before yào; la falls sharply."),
    ("pack-t2-t3", "keyima", "可以吗", "ke3 yi3 ma5", "is it okay?", "Sandhi: kě rises to ké, yǐ stays low, ma is light."),
    ("pack-t2-t3", "woyeshi", "我也是", "wo3 ye3 shi4", "me too", "Sandhi: wǒ rises to wó, yě stays low, then a sharp fall on shì."),
    ("pack-t2-t3", "meiyouqian", "没有钱", "mei2 you3 qian2", "have no money", "Rise on méi, dip low on yǒu, then rise again on qián."),
    ("pack-t2-t3", "haopengyou", "好朋友", "hao3 peng2 you5", "good friend", "Half-3rd on hǎo, rise on péng, then a light neutral you."),
    ("pack-sandhi", "buyao", "不要", "bu4 yao4", "don't want", "Sandhi: bù turns into rising bú before yào."),
    ("pack-sandhi", "bushi", "不是", "bu4 shi4", "is not", "Sandhi: bù turns into rising bú before shì."),
    ("pack-sandhi", "yidianr", "一点儿", "yi1 dianr3", "a little", "Sandhi: yī turns into falling yì before diǎnr; the 儿 rides on diǎn."),
    ("pack-sandhi", "wohenhao", "我很好", "wo3 hen3 hao3", "I'm fine", "Triple Tone 3: wǒ and hěn both rise (wó hén), then hǎo dips low."),
    ("pack-sentences", "huochezhan", "请问去火车站怎么走", "qing3 wen4 qu4 huo3 che1 zhan4 zen3 me5 zou3", "excuse me, how do I get to the train station?", "Half-3rd on qǐng, a run of falls, then huǒ and zěn each stay low; end with a low zǒu."),
    ("pack-sentences", "bingkafei", "我想来一杯冰咖啡", "wo3 xiang3 lai2 yi1 bei1 bing1 ka1 fei1", "I'd like an iced coffee", "Sandhi: wǒ xiǎng becomes wó xiǎng, yī turns falling yì before bēi, then hold bēi bīng kā fēi high and flat."),
    ("pack-sentences", "tingbudong", "不好意思我听不懂", "bu4 hao3 yi4 si5 wo3 ting1 bu5 dong3", "sorry, I don't understand", "Keep hǎo low, a light neutral si and bu, and end on a low dǒng."),
    ("pack-sentences", "zaishuoyibian", "可以再说一遍吗", "ke3 yi3 zai4 shuo1 yi1 bian4 ma5", "could you say that again?", "Sandhi: kě becomes ké before yǐ, yī turns rising yí before biàn, and ma stays light."),
    ("pack-sentences", "taiguile", "这个多少钱太贵了", "zhe4 ge5 duo1 shao5 qian2 tai4 gui4 le5", "how much is this? too expensive!", "Light neutral ge and shao, rise on qián, then two sharp falls on tài guì."),
    ("pack-sentences", "tianqi", "今天天气真不错", "jin1 tian1 tian1 qi4 zhen1 bu4 cuo4", "the weather is great today", "Three high flat syllables, a fall on qì, then bù turns into bú before cuò."),
    ("pack-sentences", "zuoshenme", "你平时喜欢做什么", "ni3 ping2 shi2 xi3 huan5 zuo4 shen2 me5", "what do you usually like to do?", "Half-3rd on nǐ, two rises, a low xǐ, a light huan, then fall on zuò and rise on shén."),
    ("pack-sentences", "badianjian", "明天早上八点见", "ming2 tian1 zao3 shang5 ba1 dian3 jian4", "see you at eight tomorrow morning", "Rise on míng, a low zǎo with a light shang, hold bā high, then dip on diǎn and fall on jiàn."),
    ("pack-sentences", "xishoujian", "请问洗手间在哪里", "qing3 wen4 xi3 shou3 jian1 zai4 na3 li3", "excuse me, where is the restroom?", "Sandhi: xǐ becomes xí before shǒu, and nǎ becomes ná before lǐ; end low on lǐ."),
    ("pack-sentences", "bangzhu", "谢谢你的帮助", "xie4 xie5 ni3 de5 bang1 zhu4", "thanks for your help", "Fall on xiè, a light xie and de around a low nǐ, then high bāng and a sharp zhù."),
)


def _pack_items() -> list[DrillItem]:
    return [
        build_item(f"{pack}-{slug}", "pack", hanzi, pinyin, english, tip=tip, pack_id=pack)
        for pack, slug, hanzi, pinyin, english, tip in PACK_PHRASES
    ]


DUEL_WORDS: tuple[tuple[str, str, str, str, str], ...] = (
    ("duel-xiongmao-panda", "熊猫", "xiong2 mao1", "panda", "Rise, then hold high and flat."),
    ("duel-xiongmao-chest", "胸毛", "xiong1 mao2", "chest hair", "Hold high and flat, then rise."),
    ("duel-qingwen-ask", "请问", "qing3 wen4", "may I ask", "Half-3rd on qǐng, then a sharp fall on wèn."),
    ("duel-qingwen-kiss", "请吻", "qing3 wen3", "please kiss", "Sandhi: qǐng rises to qíng, wěn dips low."),
    ("duel-yanjing-glasses", "眼镜", "yan3 jing4", "glasses", "Low yǎn, then a sharp fall on jìng."),
    ("duel-yanjing-eyes", "眼睛", "yan3 jing5", "eyes", "Low yǎn, then a short, light jing."),
    ("duel-lianxi-practice", "练习", "lian4 xi2", "to practice", "Sharp fall on liàn, then rise on xí."),
    ("duel-lianxi-contact", "联系", "lian2 xi4", "to contact", "Rise on lián, then fall sharply on xì."),
    ("duel-ba-eight", "八", "ba1", "eight", "High and completely flat."),
    ("duel-ba-dad", "爸", "ba4", "dad", "Sharp fall from high to low."),
    ("duel-tongzhi-notice", "通知", "tong1 zhi1", "to notify", "Two high flat syllables."),
    ("duel-tongzhi-comrade", "同志", "tong2 zhi4", "comrade", "Rise on tóng, then fall sharply on zhì."),
    ("duel-lishi-history", "历史", "li4 shi3", "history", "Sharp fall on lì, then settle low on shǐ."),
    ("duel-lixi-interest", "利息", "li4 xi1", "interest (money)", "Sharp fall on lì, then a high flat xī."),
)


def _duel_items() -> list[DrillItem]:
    return [
        build_item(item_id, "duel", hanzi, pinyin, english, tip=tip)
        for item_id, hanzi, pinyin, english, tip in DUEL_WORDS
    ]


def get_duels() -> list[DuelSpec]:
    return [
        DuelSpec("duel-shuijiao", "水饺 vs 睡觉", "Dumplings dip low; sleep falls twice.", "sandhi-shuijiao-dumpling", "sandhi-shuijiao-sleep"),
        DuelSpec("duel-mai", "买 vs 卖", "Buy stays low; sell falls from the top.", "single-mai3", "single-mai4"),
        DuelSpec("duel-xiongmao", "熊猫 vs 胸毛", "Panda rises then holds; chest hair holds then rises.", "duel-xiongmao-panda", "duel-xiongmao-chest"),
        DuelSpec("duel-qingwen", "请问 vs 请吻", "Ask ends with a fall; kiss ends low.", "duel-qingwen-ask", "duel-qingwen-kiss"),
        DuelSpec("duel-yanjing", "眼镜 vs 眼睛", "Glasses end with a fall; eyes end light.", "duel-yanjing-glasses", "duel-yanjing-eyes"),
        DuelSpec("duel-lianxi", "练习 vs 联系", "Practice falls then rises; contact rises then falls.", "duel-lianxi-practice", "duel-lianxi-contact"),
        DuelSpec("duel-ma-1-3", "妈 vs 马", "Mother stays high and flat; horse dips low.", "single-ma1", "single-ma3"),
        DuelSpec("duel-ma-2-4", "麻 vs 骂", "Hemp rises; scold falls.", "single-ma2", "single-ma4"),
        DuelSpec("duel-shi", "诗 vs 是", "Poem stays high and flat; 'to be' falls sharply.", "single-shi1", "single-shi4"),
        DuelSpec("duel-ba", "八 vs 爸", "Eight stays high and flat; dad falls sharply.", "duel-ba-eight", "duel-ba-dad"),
        DuelSpec("duel-tongzhi", "通知 vs 同志", "Notify stays high; comrade rises then falls.", "duel-tongzhi-notice", "duel-tongzhi-comrade"),
        DuelSpec("duel-lishi", "历史 vs 利息", "History ends low; interest ends high.", "duel-lishi-history", "duel-lixi-interest"),
    ]


def get_packs() -> list[PackSpec]:
    return [
        PackSpec(
            "pack-essentials",
            "Everyday Essentials",
            "Polite phrases you will say every day.",
            tuple(f"pack-essentials-{slug}" for pk, slug, *_ in PACK_PHRASES if pk == "pack-essentials"),
        ),
        PackSpec(
            "pack-food",
            "Food & Coffee",
            "Ordering, paying and asking about food.",
            tuple(f"pack-food-{slug}" for pk, slug, *_ in PACK_PHRASES if pk == "pack-food"),
        ),
        PackSpec(
            "pack-t2-t3",
            "T2 vs T3 Boss Fight",
            "Rising versus low tones, including sandhi traps.",
            (
                "pair-2-3-b",
                "pair-2-3-e",
                "pair-3-3-b",
                "pair-3-2",
                "sandhi-henhao",
                "pack-t2-t3-keyima",
                "pack-t2-t3-woyeshi",
                "pack-t2-t3-meiyouqian",
                "pack-t2-t3-haopengyou",
            ),
        ),
        PackSpec(
            "pack-sandhi",
            "一 · 不 · Triple-T3 Sandhi",
            "Tone changes for 一, 不 and consecutive third tones.",
            (
                "sandhi-budui",
                "sandhi-yige",
                "sandhi-yiqi",
                "sandhi-woxiangmai",
                "pack-sandhi-buyao",
                "pack-sandhi-bushi",
                "pack-sandhi-yidianr",
                "pack-sandhi-wohenhao",
            ),
        ),
        PackSpec(
            "pack-sentences",
            "Real Sentences · 5–10 Syllables",
            "Full phrases for asking, ordering and chatting.",
            tuple(f"pack-sentences-{slug}" for pk, slug, *_ in PACK_PHRASES if pk == "pack-sentences"),
        ),
    ]


def is_canonical(item: DrillItem) -> bool:
    return item.category in CANONICAL_CATEGORIES and not item.pair_rank


CURRICULUM_BY_ID: dict[str, DrillItem] = {item.id: item for item in get_curriculum()}
DUELS_BY_ID: dict[str, DuelSpec] = {duel.id: duel for duel in get_duels()}
PACKS_BY_ID: dict[str, PackSpec] = {pack.id: pack for pack in get_packs()}
