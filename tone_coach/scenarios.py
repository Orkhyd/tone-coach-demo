from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from .curriculum import DrillItem, build_item
from .hanzi import hanzi_chars, hanzi_to_numbered, normalize_base

MATCH_THRESHOLD = 0.6
MAX_LINE_SYLLABLES = 12
MAX_LINE_CHARS = 24
MIN_TURNS = 4
MAX_TURNS = 6
MIN_REPLIES = 2
MAX_REPLIES = 3
FOLLOW = -1
END = None
HINT_KINDS = ("gloss", "pinyin", "hanzi")
SCENARIO_CATEGORY = "scenario"
NEGATIONS = frozenset("不没别")


@dataclass(frozen=True)
class Line:
    hanzi: str
    pinyin: str
    gloss: str


@dataclass(frozen=True)
class Reply:
    hanzi: str
    pinyin: str
    gloss: str
    next_turn: int | None = FOLLOW


@dataclass(frozen=True)
class Turn:
    npc: Line
    cue: str
    replies: tuple[Reply, ...]


@dataclass(frozen=True)
class Scenario:
    id: str
    title: str
    title_hanzi: str
    setting: str
    npc_role: str
    learner_role: str
    turns: tuple[Turn, ...]
    closing: Line


@dataclass(frozen=True)
class Match:
    index: int
    similarity: float
    matched: bool


SCENARIOS: tuple[Scenario, ...] = (
    Scenario(
        id="cafe",
        title="Ordering at a café",
        title_hanzi="在咖啡馆",
        setting="A small café near the office. You order a drink and pay at the counter.",
        npc_role="barista",
        learner_role="customer",
        turns=(
            Turn(
                npc=Line("欢迎光临！想喝什么？", "huan1 ying2 guang1 lin2 xiang3 he1 shen2 me5", "Welcome! What would you like to drink?"),
                cue="Order a drink.",
                replies=(
                    Reply("我要一杯咖啡。", "wo3 yao4 yi1 bei1 ka1 fei1", "I'd like a coffee.", 1),
                    Reply("我想喝茶。", "wo3 xiang3 he1 cha2", "I'd like some tea.", 2),
                ),
            ),
            Turn(
                npc=Line("要热的还是冰的？", "yao4 re4 de5 hai2 shi4 bing1 de5", "Hot or iced?"),
                cue="Choose hot or iced.",
                replies=(
                    Reply("热的，谢谢。", "re4 de5 xie4 xie5", "Hot, thanks."),
                    Reply("冰的。", "bing1 de5", "Iced."),
                ),
            ),
            Turn(
                npc=Line("要大杯还是小杯？", "yao4 da4 bei1 hai2 shi4 xiao3 bei1", "Large or small?"),
                cue="Pick a size.",
                replies=(
                    Reply("大杯。", "da4 bei1", "Large."),
                    Reply("小杯就好。", "xiao3 bei1 jiu4 hao3", "A small one is fine."),
                ),
            ),
            Turn(
                npc=Line("在这里喝还是带走？", "zai4 zhe4 li3 he1 hai2 shi4 dai4 zou3", "For here or to go?"),
                cue="Say where you will drink it.",
                replies=(
                    Reply("带走，谢谢。", "dai4 zou3 xie4 xie5", "To go, thanks."),
                    Reply("在这里喝。", "zai4 zhe4 li3 he1", "For here."),
                ),
            ),
            Turn(
                npc=Line("一共二十八块。", "yi1 gong4 er4 shi2 ba1 kuai4", "That's 28 kuai altogether."),
                cue="Pay.",
                replies=(
                    Reply("可以用手机付吗？", "ke3 yi3 yong4 shou3 ji1 fu4 ma5", "Can I pay by phone?", END),
                    Reply("好的，给你。", "hao3 de5 gei3 ni3", "OK, here you go.", END),
                ),
            ),
        ),
        closing=Line("好的，请稍等。", "hao3 de5 qing3 shao1 deng3", "OK, one moment please."),
    ),
    Scenario(
        id="market",
        title="Street market and prices",
        title_hanzi="在市场买水果",
        setting="A fruit stall at a street market. You buy fruit and bargain a little over the price.",
        npc_role="fruit seller",
        learner_role="shopper",
        turns=(
            Turn(
                npc=Line("欢迎，你要买什么？", "huan1 ying2 ni3 yao4 mai3 shen2 me5", "Welcome, what would you like to buy?"),
                cue="Say which fruit you want.",
                replies=(
                    Reply("我想买苹果。", "wo3 xiang3 mai3 ping2 guo3", "I'd like to buy apples.", 1),
                    Reply("我要两斤香蕉。", "wo3 yao4 liang3 jin1 xiang1 jiao1", "I want a kilo of bananas.", 2),
                ),
            ),
            Turn(
                npc=Line("苹果很新鲜，要几个？", "ping2 guo3 hen3 xin1 xian1 yao4 ji3 ge4", "The apples are fresh, how many?"),
                cue="Say how many.",
                replies=(
                    Reply("来五个。", "lai2 wu3 ge4", "Five, please.", 3),
                    Reply("给我三个吧。", "gei3 wo3 san1 ge4 ba5", "Give me three.", 3),
                ),
            ),
            Turn(
                npc=Line("香蕉很甜，你要几斤？", "xiang1 jiao1 hen3 tian2 ni3 yao4 ji3 jin1", "The bananas are sweet, how many jin?"),
                cue="Say how much you want.",
                replies=(
                    Reply("来两斤。", "lai2 liang3 jin1", "Two jin, please."),
                    Reply("要三斤，谢谢。", "yao4 san1 jin1 xie4 xie5", "Three jin, thanks."),
                ),
            ),
            Turn(
                npc=Line("总共十五块。", "zong3 gong4 shi2 wu3 kuai4", "That's fifteen kuai in total."),
                cue="React to the price.",
                replies=(
                    Reply("太贵了，便宜点吧。", "tai4 gui4 le5 pian2 yi5 dian3 ba5", "Too expensive, make it cheaper.", 4),
                    Reply("好的，我买了。", "hao3 de5 wo3 mai3 le5", "OK, I'll take it.", END),
                ),
            ),
            Turn(
                npc=Line("好吧，算你十三块。", "hao3 ba5 suan4 ni3 shi2 san1 kuai4", "Fine, thirteen kuai for you."),
                cue="Close the deal.",
                replies=(
                    Reply("谢谢，给你钱。", "xie4 xie5 gei3 ni3 qian2", "Thanks, here's the money.", END),
                    Reply("太好了，谢谢！", "tai4 hao3 le5 xie4 xie5", "Great, thank you!", END),
                ),
            ),
        ),
        closing=Line("慢走，欢迎再来。", "man4 zou3 huan1 ying2 zai4 lai2", "Take care, come again."),
    ),
    Scenario(
        id="taxi",
        title="Taxi and directions",
        title_hanzi="坐出租车",
        setting="You get into a taxi outside the train station and tell the driver where to go.",
        npc_role="taxi driver",
        learner_role="passenger",
        turns=(
            Turn(
                npc=Line("上车吧，去哪里？", "shang4 che1 ba5 qu4 na3 li3", "Hop in, where to?"),
                cue="Say your destination.",
                replies=(
                    Reply("请去火车站。", "qing3 qu4 huo3 che1 zhan4", "To the train station, please.", 1),
                    Reply("我要去机场。", "wo3 yao4 qu4 ji1 chang3", "I need to go to the airport.", 2),
                ),
            ),
            Turn(
                npc=Line("火车站有点远，要二十分钟。", "huo3 che1 zhan4 you3 dian3 yuan3 yao4 er4 shi2 fen1 zhong1", "The station is a bit far, twenty minutes."),
                cue="Respond to the time.",
                replies=(
                    Reply("没关系，我不着急。", "mei2 guan1 xi5 wo3 bu4 zhao2 ji2", "No problem, I'm not in a hurry.", 3),
                    Reply("能开快点吗？", "neng2 kai1 kuai4 dian3 ma5", "Can you drive a bit faster?", 3),
                ),
            ),
            Turn(
                npc=Line("去机场要走高速，可以吗？", "qu4 ji1 chang3 yao4 zou3 gao1 su4 ke3 yi3 ma5", "To the airport we take the highway, OK?"),
                cue="Decide about the highway.",
                replies=(
                    Reply("好的，走高速。", "hao3 de5 zou3 gao1 su4", "OK, take the highway."),
                    Reply("不用，走大路吧。", "bu4 yong4 zou3 da4 lu4 ba5", "No need, take the main road."),
                ),
            ),
            Turn(
                npc=Line("到了，总共四十块。", "dao4 le5 zong3 gong4 si4 shi2 kuai4", "We're here, forty kuai in total."),
                cue="Pay, or ask for a receipt.",
                replies=(
                    Reply("给你，不用找了。", "gei3 ni3 bu4 yong4 zhao3 le5", "Here you go, keep the change.", END),
                    Reply("可以开发票吗？", "ke3 yi3 kai1 fa1 piao4 ma5", "Can you give me a receipt?", 4),
                ),
            ),
            Turn(
                npc=Line("好的，发票给你。", "hao3 de5 fa1 piao4 gei3 ni3", "Sure, here is your receipt."),
                cue="Respond.",
                replies=(
                    Reply("好的，谢谢。", "hao3 de5 xie4 xie5", "OK, thanks.", END),
                    Reply("谢谢，再见！", "xie4 xie5 zai4 jian4", "Thanks, goodbye!", END),
                ),
            ),
        ),
        closing=Line("慢走，再见！", "man4 zou3 zai4 jian4", "Take care, goodbye!"),
    ),
    Scenario(
        id="meet",
        title="Meeting someone new",
        title_hanzi="认识新朋友",
        setting="At a friend's party you start chatting with someone you have never met.",
        npc_role="new acquaintance",
        learner_role="guest",
        turns=(
            Turn(
                npc=Line("我叫王明，你呢？", "wo3 jiao4 wang2 ming2 ni3 ne5", "I'm Wang Ming, and you?"),
                cue="Introduce yourself.",
                replies=(
                    Reply("我叫李红，你好。", "wo3 jiao4 li3 hong2 ni3 hao3", "I'm Li Hong, hello.", 1),
                    Reply("我姓林，很高兴认识你。", "wo3 xing4 lin2 hen3 gao1 xing4 ren4 shi5 ni3", "My surname is Lin, nice to meet you.", 2),
                ),
            ),
            Turn(
                npc=Line("你是哪国人？", "ni3 shi4 na3 guo2 ren2", "Which country are you from?"),
                cue="Say where you are from.",
                replies=(
                    Reply("我是法国人。", "wo3 shi4 fa3 guo2 ren2", "I'm French.", 3),
                    Reply("我从日本来。", "wo3 cong2 ri4 ben3 lai2", "I come from Japan.", 3),
                ),
            ),
            Turn(
                npc=Line("你的汉语说得真好！", "ni3 de5 han4 yu3 shuo1 de5 zhen1 hao3", "Your Chinese is really good!"),
                cue="Reply to the compliment.",
                replies=(
                    Reply("谢谢，我学了两年。", "xie4 xie5 wo3 xue2 le5 liang3 nian2", "Thanks, I studied for two years."),
                    Reply("不好意思，我还在学。", "bu4 hao3 yi4 si5 wo3 hai2 zai4 xue2", "You're too kind, I'm still learning."),
                ),
            ),
            Turn(
                npc=Line("我们加个微信吧？", "wo3 men5 jia1 ge5 wei1 xin4 ba5", "Shall we add each other on WeChat?"),
                cue="Accept, or give an excuse.",
                replies=(
                    Reply("好的，我扫你的码。", "hao3 de5 wo3 sao3 ni3 de5 ma3", "OK, I'll scan your code.", END),
                    Reply("不好意思，我没带手机。", "bu4 hao3 yi4 si5 wo3 mei2 dai4 shou3 ji1", "Sorry, I didn't bring my phone.", 4),
                ),
            ),
            Turn(
                npc=Line("没关系，下次再见。", "mei2 guan1 xi5 xia4 ci4 zai4 jian4", "No problem, see you next time."),
                cue="Say goodbye.",
                replies=(
                    Reply("好的，下次见。", "hao3 de5 xia4 ci4 jian4", "OK, see you next time.", END),
                    Reply("谢谢，再见！", "xie4 xie5 zai4 jian4", "Thanks, goodbye!", END),
                ),
            ),
        ),
        closing=Line("很高兴认识你，再见！", "hen3 gao1 xing4 ren4 shi5 ni3 zai4 jian4", "Nice to meet you, goodbye!"),
    ),
    Scenario(
        id="restaurant",
        title="Ordering at a restaurant",
        title_hanzi="在饭馆吃饭",
        setting="A small noodle restaurant at dinner time. You get a table, order food and ask for the bill.",
        npc_role="waiter",
        learner_role="diner",
        turns=(
            Turn(
                npc=Line("几位？这边请。", "ji3 wei4 zhe4 bian1 qing3", "How many people? This way please."),
                cue="Say how many of you there are.",
                replies=(
                    Reply("两位。", "liang3 wei4", "Two."),
                    Reply("我们三个人。", "wo3 men5 san1 ge4 ren2", "There are three of us."),
                ),
            ),
            Turn(
                npc=Line("这是菜单，想吃点什么？", "zhe4 shi4 cai4 dan1 xiang3 chi1 dian3 shen2 me5", "Here's the menu, what would you like?"),
                cue="Order, or ask for a recommendation.",
                replies=(
                    Reply("来碗牛肉面。", "lai2 wan3 niu2 rou4 mian4", "A bowl of beef noodles.", 2),
                    Reply("有什么好吃的？", "you3 shen2 me5 hao3 chi1 de5", "What's good here?", 3),
                ),
            ),
            Turn(
                npc=Line("要辣的吗？", "yao4 la4 de5 ma5", "Spicy?"),
                cue="Say how spicy.",
                replies=(
                    Reply("不要太辣。", "bu4 yao4 tai4 la4", "Not too spicy.", 4),
                    Reply("我要辣的。", "wo3 yao4 la4 de5", "Yes, spicy.", 4),
                ),
            ),
            Turn(
                npc=Line("我们的鱼很好吃，要吗？", "wo3 men5 de5 yu2 hen3 hao3 chi1 yao4 ma5", "Our fish is very good, want some?"),
                cue="Take the recommendation or decline.",
                replies=(
                    Reply("好，就吃鱼吧。", "hao3 jiu4 chi1 yu2 ba5", "OK, I'll have the fish."),
                    Reply("不用，我吃面吧。", "bu4 yong4 wo3 chi1 mian4 ba5", "No thanks, I'll have noodles."),
                ),
            ),
            Turn(
                npc=Line("还要别的吗？", "hai2 yao4 bie2 de5 ma5", "Anything else?"),
                cue="Finish ordering or ask for the bill.",
                replies=(
                    Reply("不要了，买单。", "bu4 yao4 le5 mai3 dan1", "No more, the bill please.", END),
                    Reply("再来杯茶。", "zai4 lai2 bei1 cha2", "One more tea.", END),
                ),
            ),
        ),
        closing=Line("好的，马上来。", "hao3 de5 ma3 shang4 lai2", "OK, coming right up."),
    ),
    Scenario(
        id="hotel",
        title="Hotel check-in",
        title_hanzi="酒店入住",
        setting="You arrive at a hotel in the evening and check in at the front desk.",
        npc_role="receptionist",
        learner_role="guest",
        turns=(
            Turn(
                npc=Line("您好，欢迎光临！", "nin2 hao3 huan1 ying2 guang1 lin2", "Hello, welcome!"),
                cue="Say you have a booking, or ask for a room.",
                replies=(
                    Reply("我订了房间。", "wo3 ding4 le5 fang2 jian1", "I booked a room.", 1),
                    Reply("还有房间吗？", "hai2 you3 fang2 jian1 ma5", "Do you still have a room?", 2),
                ),
            ),
            Turn(
                npc=Line("请给我您的护照。", "qing3 gei3 wo3 nin2 de5 hu4 zhao4", "Your passport, please."),
                cue="Hand over your passport.",
                replies=(
                    Reply("好的，给你。", "hao3 de5 gei3 ni3", "OK, here you go.", 3),
                    Reply("护照在这里。", "hu4 zhao4 zai4 zhe4 li3", "The passport is here.", 3),
                ),
            ),
            Turn(
                npc=Line("有的，您要住几天？", "you3 de5 nin2 yao4 zhu4 ji3 tian1", "Yes, we do. How many nights?"),
                cue="Say how long you will stay.",
                replies=(
                    Reply("两天，谢谢。", "liang3 tian1 xie4 xie5", "Two days, thanks."),
                    Reply("我想住三天。", "wo3 xiang3 zhu4 san1 tian1", "I'd like to stay three days."),
                ),
            ),
            Turn(
                npc=Line("房间在六楼，要早餐吗？", "fang2 jian1 zai4 liu4 lou2 yao4 zao3 can1 ma5", "The room is on the sixth floor, breakfast?"),
                cue="Say whether you want breakfast.",
                replies=(
                    Reply("要，几点开始？", "yao4 ji3 dian3 kai1 shi3", "Yes, when does it start?", 4),
                    Reply("不要，谢谢。", "bu4 yao4 xie4 xie5", "No, thanks.", END),
                ),
            ),
            Turn(
                npc=Line("早餐七点到十点。", "zao3 can1 qi1 dian3 dao4 shi2 dian3", "Breakfast is from seven to ten."),
                cue="Acknowledge.",
                replies=(
                    Reply("好的，谢谢你。", "hao3 de5 xie4 xie5 ni3", "OK, thank you.", END),
                    Reply("知道了。", "zhi1 dao4 le5", "Got it.", END),
                ),
            ),
        ),
        closing=Line("这是您的房卡，电梯在左边。", "zhe4 shi4 nin2 de5 fang2 ka3 dian4 ti1 zai4 zuo3 bian1", "Here is your key card. The lift is on the left."),
    ),
    Scenario(
        id="clothes",
        title="Clothes shopping",
        title_hanzi="买衣服",
        setting="A clothes shop. You look for a top or trousers, try them on and decide.",
        npc_role="shop assistant",
        learner_role="customer",
        turns=(
            Turn(
                npc=Line("欢迎光临，想看什么？", "huan1 ying2 guang1 lin2 xiang3 kan4 shen2 me5", "Welcome, what are you looking for?"),
                cue="Say what you want to see.",
                replies=(
                    Reply("我想买件衣服。", "wo3 xiang3 mai3 jian4 yi1 fu5", "I'd like to buy some clothes.", 1),
                    Reply("我想看裤子。", "wo3 xiang3 kan4 ku4 zi5", "I'd like to see trousers.", 2),
                ),
            ),
            Turn(
                npc=Line("这件白色的很好看。", "zhe4 jian4 bai2 se4 de5 hen3 hao3 kan4", "This white one looks great."),
                cue="Ask to try it, or ask about colours.",
                replies=(
                    Reply("我可以试试吗？", "wo3 ke3 yi3 shi4 shi5 ma5", "May I try it on?", 3),
                    Reply("有别的颜色吗？", "you3 bie2 de5 yan2 se4 ma5", "Do you have other colours?", 3),
                ),
            ),
            Turn(
                npc=Line("这条蓝色的很好看。", "zhe4 tiao2 lan2 se4 de5 hen3 hao3 kan4", "This blue pair looks great."),
                cue="Ask to try them, or ask about sizes.",
                replies=(
                    Reply("可以试穿吗？", "ke3 yi3 shi4 chuan1 ma5", "Can I try them on?"),
                    Reply("有大号的吗？", "you3 da4 hao4 de5 ma5", "Do you have a large?"),
                ),
            ),
            Turn(
                npc=Line("怎么样？合适吗？", "zen3 me5 yang4 he2 shi4 ma5", "How is it? Does it fit?"),
                cue="Say whether it fits.",
                replies=(
                    Reply("很合适，多少钱？", "hen3 he2 shi4 duo1 shao3 qian2", "It fits well, how much?", 4),
                    Reply("有点大，有小的吗？", "you3 dian3 da4 you3 xiao3 de5 ma5", "A bit big, do you have a smaller one?", 5),
                ),
            ),
            Turn(
                npc=Line("两百块。", "liang3 bai3 kuai4", "Two hundred kuai."),
                cue="React to the price.",
                replies=(
                    Reply("太贵了，便宜点吧。", "tai4 gui4 le5 pian2 yi5 dian3 ba5", "Too expensive, make it cheaper.", END),
                    Reply("好的，我买了。", "hao3 de5 wo3 mai3 le5", "OK, I'll take it.", END),
                ),
            ),
            Turn(
                npc=Line("好的，我去拿小号的。", "hao3 de5 wo3 qu4 na2 xiao3 hao4 de5", "OK, I'll get a smaller size."),
                cue="Wait politely.",
                replies=(
                    Reply("谢谢，我等你。", "xie4 xie5 wo3 deng3 ni3", "Thanks, I'll wait.", END),
                    Reply("好的，麻烦你了。", "hao3 de5 ma2 fan5 ni3 le5", "OK, sorry for the trouble.", END),
                ),
            ),
        ),
        closing=Line("谢谢光临，再见！", "xie4 xie5 guang1 lin2 zai4 jian4", "Thanks for coming, goodbye!"),
    ),
    Scenario(
        id="phone",
        title="Making plans by phone",
        title_hanzi="打电话约朋友",
        setting="You phone a friend to arrange a dinner together this weekend.",
        npc_role="friend",
        learner_role="caller",
        turns=(
            Turn(
                npc=Line("喂，哪位？", "wei4 na3 wei4", "Hello, who is this?"),
                cue="Say who you are.",
                replies=(
                    Reply("我是小李。", "wo3 shi4 xiao3 li3", "It's Xiao Li.", 1),
                    Reply("是我呀，你在忙吗？", "shi4 wo3 ya5 ni3 zai4 mang2 ma5", "It's me, are you busy?", 2),
                ),
            ),
            Turn(
                npc=Line("好久不见，你找我有事吗？", "hao3 jiu3 bu4 jian4 ni3 zhao3 wo3 you3 shi4 ma5", "Long time no see, do you need something?"),
                cue="Say why you are calling.",
                replies=(
                    Reply("周末有空吗？", "zhou1 mo4 you3 kong4 ma5", "Are you free at the weekend?", 3),
                    Reply("我想请你吃饭。", "wo3 xiang3 qing3 ni3 chi1 fan4", "I'd like to invite you to dinner.", 3),
                ),
            ),
            Turn(
                npc=Line("不忙，有什么事吗？", "bu4 mang2 you3 shen2 me5 shi4 ma5", "Not busy, what's up?"),
                cue="Say why you are calling.",
                replies=(
                    Reply("周末我们吃饭吧。", "zhou1 mo4 wo3 men5 chi1 fan4 ba5", "Let's have dinner at the weekend."),
                    Reply("你周末有时间吗？", "ni3 zhou1 mo4 you3 shi2 jian1 ma5", "Do you have time this weekend?"),
                ),
            ),
            Turn(
                npc=Line("好啊，星期六还是星期天？", "hao3 a5 xing1 qi1 liu4 hai2 shi4 xing1 qi1 tian1", "Sure, Saturday or Sunday?"),
                cue="Pick a day.",
                replies=(
                    Reply("星期六晚上。", "xing1 qi1 liu4 wan3 shang5", "Saturday evening.", 4),
                    Reply("我星期天有空。", "wo3 xing1 qi1 tian1 you3 kong4", "I'm free on Sunday.", 5),
                ),
            ),
            Turn(
                npc=Line("星期六不错，几点见？", "xing1 qi1 liu4 bu4 cuo4 ji3 dian3 jian4", "Saturday is good, what time?"),
                cue="Suggest a time.",
                replies=(
                    Reply("晚上六点吧。", "wan3 shang5 liu4 dian3 ba5", "Six in the evening.", END),
                    Reply("下午三点怎么样？", "xia4 wu3 san1 dian3 zen3 me5 yang4", "How about three in the afternoon?", END),
                ),
            ),
            Turn(
                npc=Line("星期天也行，几点见？", "xing1 qi1 tian1 ye3 xing2 ji3 dian3 jian4", "Sunday works too, what time?"),
                cue="Suggest a time.",
                replies=(
                    Reply("中午十二点吧。", "zhong1 wu3 shi2 er4 dian3 ba5", "Twelve at noon.", END),
                    Reply("下午四点怎么样？", "xia4 wu3 si4 dian3 zen3 me5 yang4", "How about four in the afternoon?", END),
                ),
            ),
        ),
        closing=Line("好，到时候见！", "hao3 dao4 shi2 hou5 jian4", "OK, see you then!"),
    ),
)

SCENARIOS_BY_ID: dict[str, Scenario] = {scenario.id: scenario for scenario in SCENARIOS}


def get_scenarios() -> list[Scenario]:
    return list(SCENARIOS)


def spoken_chars(text: str) -> str:
    return "".join(hanzi_chars(text))


def resolve_next(scenario: Scenario, turn_index: int, reply: Reply) -> int | None:
    if reply.next_turn == FOLLOW:
        following = turn_index + 1
        return following if following < len(scenario.turns) else None
    return reply.next_turn


def npc_item_id(scenario_id: str, turn_index: int) -> str:
    return f"scn-{scenario_id}-t{turn_index}-npc"


def reply_item_id(scenario_id: str, turn_index: int, reply_index: int) -> str:
    return f"scn-{scenario_id}-t{turn_index}-r{reply_index}"


def closing_item_id(scenario_id: str) -> str:
    return f"scn-{scenario_id}-closing"


def line_item(item_id: str, line: Line | Reply) -> DrillItem:
    return build_item(item_id, SCENARIO_CATEGORY, spoken_chars(line.hanzi), line.pinyin, line.gloss)


def npc_item(scenario: Scenario, turn_index: int) -> DrillItem:
    return line_item(npc_item_id(scenario.id, turn_index), scenario.turns[turn_index].npc)


def reply_item(scenario: Scenario, turn_index: int, reply_index: int) -> DrillItem:
    reply = scenario.turns[turn_index].replies[reply_index]
    return line_item(reply_item_id(scenario.id, turn_index, reply_index), reply)


def closing_item(scenario: Scenario) -> DrillItem:
    return line_item(closing_item_id(scenario.id), scenario.closing)


def scenario_items(scenario: Scenario) -> list[DrillItem]:
    items: list[DrillItem] = []
    for t, turn in enumerate(scenario.turns):
        items.append(npc_item(scenario, t))
        items.extend(reply_item(scenario, t, r) for r in range(len(turn.replies)))
    items.append(closing_item(scenario))
    return items


def all_scenario_items() -> dict[str, DrillItem]:
    return {item.id: item for scenario in SCENARIOS for item in scenario_items(scenario)}


SCENARIO_ITEMS_BY_ID: dict[str, DrillItem] = all_scenario_items()


def _sound_bases(chars: list[str]) -> list[str]:
    return [normalize_base(syllable) for syllable in hanzi_to_numbered("".join(chars))]


def similarity(heard: str, target: str) -> float:
    heard_chars = hanzi_chars(heard)
    target_chars = hanzi_chars(target)
    if not heard_chars or not target_chars:
        return 0.0
    by_char = SequenceMatcher(None, heard_chars, target_chars, autojunk=False).ratio()
    by_sound = SequenceMatcher(None, _sound_bases(heard_chars), _sound_bases(target_chars), autojunk=False).ratio()
    return round(max(by_char, by_sound), 3)


def negations(text: str) -> frozenset[str]:
    return frozenset(char for char in hanzi_chars(text) if char in NEGATIONS)


def match_reply(transcript: str, turn: Turn, threshold: float = MATCH_THRESHOLD) -> Match:
    heard = negations(transcript)
    best_index, best_score = 0, -1.0
    best_agreeing, agreeing_score = -1, -1.0
    for index, reply in enumerate(turn.replies):
        score = similarity(transcript, reply.hanzi)
        if score > best_score:
            best_index, best_score = index, score
        if negations(reply.hanzi) == heard and score > agreeing_score:
            best_agreeing, agreeing_score = index, score
    if best_agreeing < 0:
        return Match(index=best_index, similarity=max(best_score, 0.0), matched=False)
    agreeing_score = max(agreeing_score, 0.0)
    return Match(index=best_agreeing, similarity=agreeing_score, matched=agreeing_score >= threshold)


def hint_level(misses: int) -> int:
    return max(1, min(len(HINT_KINDS), misses))


def hint_kind(level: int) -> str:
    return HINT_KINDS[max(1, min(len(HINT_KINDS), level)) - 1]


def _line_dict(line: Line | Reply, item: DrillItem) -> dict[str, Any]:
    return {"hanzi": line.hanzi, "pinyin": line.pinyin, "gloss": line.gloss, "item_id": item.id, "item": item.to_dict()}


def scenario_to_dict(scenario: Scenario) -> dict[str, Any]:
    turns: list[dict[str, Any]] = []
    for t, turn in enumerate(scenario.turns):
        replies = [
            {
                **_line_dict(reply, reply_item(scenario, t, r)),
                "index": r,
                "next_turn": resolve_next(scenario, t, reply),
            }
            for r, reply in enumerate(turn.replies)
        ]
        turns.append({"index": t, "cue": turn.cue, "npc": _line_dict(turn.npc, npc_item(scenario, t)), "replies": replies})
    return {
        "id": scenario.id,
        "title": scenario.title,
        "title_hanzi": scenario.title_hanzi,
        "setting": scenario.setting,
        "npc_role": scenario.npc_role,
        "learner_role": scenario.learner_role,
        "turns": turns,
        "closing": _line_dict(scenario.closing, closing_item(scenario)),
    }
