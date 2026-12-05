from __future__ import annotations

import random

HANDWRITTEN_SENTENCES: tuple[tuple[str, str], ...] = (
    ("我家有四口人", "wo3 jia1 you3 si4 kou3 ren2"),
    ("你家住在哪里", "ni3 jia1 zhu4 zai4 na3 li3"),
    ("他妈妈是医生", "ta1 ma1 ma5 shi4 yi1 sheng1"),
    ("我哥哥在学校学习", "wo3 ge1 ge5 zai4 xue2 xiao4 xue2 xi2"),
    ("今天晚上你有空吗", "jin1 tian1 wan3 shang5 ni3 you3 kong4 ma5"),
    ("明年我想去上海", "ming2 nian2 wo3 xiang3 qu4 shang4 hai3"),
    ("外面下大雨了", "wai4 mian5 xia4 da4 yu3 le5"),
    ("这个周末天气很好", "zhe4 ge5 zhou1 mo4 tian1 qi4 hen3 hao3"),
    ("她每天早上跑步", "ta1 mei3 tian1 zao3 shang5 pao3 bu4"),
    ("我们坐地铁去公司", "wo3 men5 zuo4 di4 tie3 qu4 gong1 si1"),
    ("请把门关上", "qing3 ba3 men2 guan1 shang4"),
    ("他正在给朋友打电话", "ta1 zheng4 zai4 gei3 peng2 you5 da3 dian4 hua4"),
    ("我想喝一杯热水", "wo3 xiang3 he1 yi1 bei1 re4 shui3"),
    ("孩子们在公园玩", "hai2 zi5 men5 zai4 gong1 yuan2 wan2"),
    ("这件衣服很漂亮", "zhe4 jian4 yi1 fu5 hen3 piao4 liang5"),
    ("他的汉语说得很好", "ta1 de5 han4 yu3 shuo1 de5 hen3 hao3"),
    ("我每天晚上十点睡觉", "wo3 mei3 tian1 wan3 shang5 shi2 dian3 shui4 jiao4"),
    ("你想吃面条还是米饭", "ni3 xiang3 chi1 mian4 tiao2 hai2 shi4 mi3 fan4"),
    ("火车几点到北京", "huo3 che1 ji3 dian3 dao4 bei3 jing1"),
    ("我的朋友住在上海", "wo3 de5 peng2 you5 zhu4 zai4 shang4 hai3"),
    ("他每个星期六打篮球", "ta1 mei3 ge4 xing1 qi1 liu4 da3 lan2 qiu2"),
    ("这家饭馆的菜很好吃", "zhe4 jia1 fan4 guan3 de5 cai4 hen3 hao3 chi1"),
    ("我想学做中国菜", "wo3 xiang3 xue2 zuo4 zhong1 guo2 cai4"),
    ("他昨晚没有睡好", "ta1 zuo2 wan3 mei2 you3 shui4 hao3"),
    ("请问这里有厕所吗", "qing3 wen4 zhe4 li3 you3 ce4 suo3 ma5"),
    ("我弟弟喜欢踢足球", "wo3 di4 di5 xi3 huan5 ti1 zu2 qiu2"),
    ("老师让我们读课文", "lao3 shi1 rang4 wo3 men5 du2 ke4 wen2"),
    ("他从家里走路去学校", "ta1 cong2 jia1 li3 zou3 lu4 qu4 xue2 xiao4"),
    ("今年夏天特别热", "jin1 nian2 xia4 tian1 te4 bie2 re4"),
    ("我最喜欢的颜色是蓝色", "wo3 zui4 xi3 huan5 de5 yan2 se4 shi4 lan2 se4"),
    ("她唱歌唱得非常好听", "ta1 chang4 ge1 chang4 de5 fei1 chang2 hao3 ting1"),
    ("请再给我一张纸", "qing3 zai4 gei3 wo3 yi1 zhang1 zhi3"),
    ("今天的车太多了", "jin1 tian1 de5 che1 tai4 duo1 le5"),
    ("我同事每天骑自行车上班", "wo3 tong2 shi4 mei3 tian1 qi2 zi4 xing2 che1 shang4 ban1"),
    ("他说他明天不来了", "ta1 shuo1 ta1 ming2 tian1 bu4 lai2 le5"),
    ("我没带手机出门", "wo3 mei2 dai4 shou3 ji1 chu1 men2"),
    ("这条裤子有点长", "zhe4 tiao2 ku4 zi5 you3 dian3 chang2"),
    ("周六我们去爬山", "zhou1 liu4 wo3 men5 qu4 pa2 shan1"),
    ("他不喝咖啡只喝茶", "ta1 bu4 he1 ka1 fei1 zhi3 he1 cha2"),
    ("你的书包在椅子旁边", "ni3 de5 shu1 bao1 zai4 yi3 zi5 pang2 bian1"),
    ("昨天晚上我睡得很早", "zuo2 tian1 wan3 shang5 wo3 shui4 de5 hen3 zao3"),
    ("我哥哥比我高很多", "wo3 ge1 ge5 bi3 wo3 gao1 hen3 duo1"),
    ("那位先生是我们的校长", "na4 wei4 xian1 sheng5 shi4 wo3 men5 de5 xiao4 zhang3"),
    ("小狗在床下面睡觉", "xiao3 gou3 zai4 chuang2 xia4 mian5 shui4 jiao4"),
    ("请你告诉我你的名字", "qing3 ni3 gao4 su5 wo3 ni3 de5 ming2 zi5"),
    ("这个问题我不太明白", "zhe4 ge5 wen4 ti2 wo3 bu4 tai4 ming2 bai5"),
    ("他们正在开会", "ta1 men5 zheng4 zai4 kai1 hui4"),
    ("我去超市买牛肉", "wo3 qu4 chao1 shi4 mai3 niu2 rou4"),
    ("她今年二十五岁", "ta1 jin1 nian2 er4 shi2 wu3 sui4"),
    ("我们学校有三百个学生", "wo3 men5 xue2 xiao4 you3 san1 bai3 ge4 xue2 sheng5"),
    ("这杯咖啡太烫了", "zhe4 bei1 ka1 fei1 tai4 tang4 le5"),
    ("他喜欢听中文歌", "ta1 xi3 huan5 ting1 zhong1 wen2 ge1"),
    ("我的手表坏了", "wo3 de5 shou3 biao3 huai4 le5"),
    ("请不要在这里抽烟", "qing3 bu4 yao4 zai4 zhe4 li3 chou1 yan1"),
    ("我家离学校很近", "wo3 jia1 li2 xue2 xiao4 hen3 jin4"),
    ("你喝茶还是喝咖啡", "ni3 he1 cha2 hai2 shi4 he1 ka1 fei1"),
    ("我哥哥在银行工作", "wo3 ge1 ge5 zai4 yin2 hang2 gong1 zuo4"),
    ("今天我不想做饭", "jin1 tian1 wo3 bu4 xiang3 zuo4 fan4"),
    ("他跑得比我快", "ta1 pao3 de5 bi3 wo3 kuai4"),
    ("办公室有一台新电脑", "ban4 gong1 shi4 you3 yi1 tai2 xin1 dian4 nao3"),
    ("周末我请大家吃饭", "zhou1 mo4 wo3 qing3 da4 jia1 chi1 fan4"),
    ("他开车开得很慢", "ta1 kai1 che1 kai1 de5 hen3 man4"),
    ("这是我第二次来中国", "zhe4 shi4 wo3 di4 er4 ci4 lai2 zhong1 guo2"),
    ("医院在银行的对面", "yi1 yuan4 zai4 yin2 hang2 de5 dui4 mian4"),
    ("我肚子饿了想吃饭", "wo3 du4 zi5 e4 le5 xiang3 chi1 fan4"),
    ("请帮我拿一下书包", "qing3 bang1 wo3 na2 yi1 xia4 shu1 bao1"),
    ("今天比昨天冷多了", "jin1 tian1 bi3 zuo2 tian1 leng3 duo1 le5"),
    ("他的女儿在读大学", "ta1 de5 nv3 er2 zai4 du2 da4 xue2"),
    ("我喜欢在海边散步", "wo3 xi3 huan5 zai4 hai3 bian1 san4 bu4"),
    ("我们先吃饭再看电影", "wo3 men5 xian1 chi1 fan4 zai4 kan4 dian4 ying3"),
    ("这个菜有点咸", "zhe4 ge5 cai4 you3 dian3 xian2"),
    ("他每次都迟到", "ta1 mei3 ci4 dou1 chi2 dao4"),
    ("请问现在几点了", "qing3 wen4 xian4 zai4 ji3 dian3 le5"),
    ("我爷爷奶奶住在农村", "wo3 ye2 ye5 nai3 nai5 zhu4 zai4 nong2 cun1"),
    ("宝宝在睡觉请小声说话", "bao3 bao5 zai4 shui4 jiao4 qing3 xiao3 sheng1 shuo1 hua4"),
    ("他是我最好的朋友", "ta1 shi4 wo3 zui4 hao3 de5 peng2 you5"),
    ("请你们安静一点", "qing3 ni3 men5 an1 jing4 yi1 dian3"),
    ("电影八点开始", "dian4 ying3 ba1 dian3 kai1 shi3"),
    ("我要买一双新鞋", "wo3 yao4 mai3 yi1 shuang1 xin1 xie2"),
    ("他在图书馆借书", "ta1 zai4 tu2 shu1 guan3 jie4 shu1"),
    ("昨天下午下了大雪", "zuo2 tian1 xia4 wu3 xia4 le5 da4 xue3"),
    ("你能说得慢一点吗", "ni3 neng2 shuo1 de5 man4 yi1 dian3 ma5"),
    ("夏天我常常去游泳", "xia4 tian1 wo3 chang2 chang2 qu4 you2 yong3"),
    ("我们公司在市中心", "wo3 men5 gong1 si1 zai4 shi4 zhong1 xin1"),
    ("这些苹果很甜", "zhe4 xie1 ping2 guo3 hen3 tian2"),
    ("你见过他的姐姐吗", "ni3 jian4 guo4 ta1 de5 jie3 jie5 ma5"),
    ("公园的花都开了", "gong1 yuan2 de5 hua1 dou1 kai1 le5"),
    ("他喝了很多啤酒", "ta1 he1 le5 hen3 duo1 pi2 jiu3"),
    ("这只猫很可爱", "zhe4 zhi1 mao1 hen3 ke3 ai4"),
    ("我要去机场接朋友", "wo3 yao4 qu4 ji1 chang3 jie1 peng2 you5"),
    ("面包做好了快来吃", "mian4 bao1 zuo4 hao3 le5 kuai4 lai2 chi1"),
    ("他中午常常吃面条", "ta1 zhong1 wu3 chang2 chang2 chi1 mian4 tiao2"),
    ("附近有一家咖啡店", "fu4 jin4 you3 yi1 jia1 ka1 fei1 dian4"),
    ("我不会游泳", "wo3 bu4 hui4 you2 yong3"),
    ("你们几个人一起去", "ni3 men5 ji3 ge4 ren2 yi1 qi3 qu4"),
    ("北京的冬天非常冷", "bei3 jing1 de5 dong1 tian1 fei1 chang2 leng3"),
    ("这个包多少钱", "zhe4 ge5 bao1 duo1 shao5 qian2"),
    ("她穿红色的裙子很好看", "ta1 chuan1 hong2 se4 de5 qun2 zi5 hen3 hao3 kan4"),
    ("我们明年夏天结婚", "wo3 men5 ming2 nian2 xia4 tian1 jie2 hun1"),
    ("请关一下空调", "qing3 guan1 yi1 xia4 kong1 tiao2"),
    ("他在中国学了两年汉语", "ta1 zai4 zhong1 guo2 xue2 le5 liang3 nian2 han4 yu3"),
    ("房间很大也很干净", "fang2 jian1 hen3 da4 ye3 hen3 gan1 jing4"),
    ("我女朋友喜欢旅游", "wo3 nv3 peng2 you5 xi3 huan5 lv3 you2"),
    ("太阳从东边出来了", "tai4 yang2 cong2 dong1 bian1 chu1 lai2 le5"),
    ("你的汉字写得真漂亮", "ni3 de5 han4 zi4 xie3 de5 zhen1 piao4 liang5"),
    ("我们坐飞机去广州", "wo3 men5 zuo4 fei1 ji1 qu4 guang3 zhou1"),
    ("学生们都在教室学习", "xue2 sheng5 men5 dou1 zai4 jiao4 shi4 xue2 xi2"),
    ("他喜欢红酒不喜欢啤酒", "ta1 xi3 huan5 hong2 jiu3 bu4 xi3 huan5 pi2 jiu3"),
    ("我感冒了想回家睡觉", "wo3 gan3 mao4 le5 xiang3 hui2 jia1 shui4 jiao4"),
    ("今天是我的生日", "jin1 tian1 shi4 wo3 de5 sheng1 ri4"),
    ("祝你生日快乐", "zhu4 ni3 sheng1 ri4 kuai4 le4"),
    ("我们都很喜欢这里", "wo3 men5 dou1 hen3 xi3 huan5 zhe4 li3"),
    ("请你在门前等我", "qing3 ni3 zai4 men2 qian2 deng3 wo3"),
    ("这条鱼多少钱一斤", "zhe4 tiao2 yu2 duo1 shao5 qian2 yi1 jin1"),
    ("他妹妹今天没来上课", "ta1 mei4 mei5 jin1 tian1 mei2 lai2 shang4 ke4"),
    ("秋天的天气不冷也不热", "qiu1 tian1 de5 tian1 qi4 bu4 leng3 ye3 bu4 re4"),
    ("我们一边走一边聊天", "wo3 men5 yi1 bian1 zou3 yi1 bian1 liao2 tian1"),
    ("我昨天丢了钱包", "wo3 zuo2 tian1 diu1 le5 qian2 bao1"),
    ("你应该多喝水", "ni3 ying1 gai1 duo1 he1 shui3"),
    ("老板今天不在公司", "lao3 ban3 jin1 tian1 bu4 zai4 gong1 si1"),
    ("上个月我去了西安", "shang4 ge4 yue4 wo3 qu4 le5 xi1 an1"),
    ("他每天都吃苹果", "ta1 mei3 tian1 dou1 chi1 ping2 guo3"),
    ("请告诉我怎么去机场", "qing3 gao4 su5 wo3 zen3 me5 qu4 ji1 chang3"),
    ("我们今晚吃饺子", "wo3 men5 jin1 wan3 chi1 jiao3 zi5"),
    ("弟弟在客厅看电视", "di4 di5 zai4 ke4 ting1 kan4 dian4 shi4"),
    ("爸爸妈妈都很高兴", "ba4 ba5 ma1 ma5 dou1 hen3 gao1 xing4"),
    ("这里的东西很便宜", "zhe4 li3 de5 dong1 xi5 hen3 pian2 yi5"),
)


Entry = tuple[str, str]

SUBJECTS: tuple[Entry, ...] = (
    ("我", "wo3"),
    ("你", "ni3"),
    ("他", "ta1"),
    ("她", "ta1"),
    ("我们", "wo3 men5"),
    ("你们", "ni3 men5"),
    ("他们", "ta1 men5"),
    ("老师", "lao3 shi1"),
    ("小李", "xiao3 li3"),
    ("我哥哥", "wo3 ge1 ge5"),
    ("我妈妈", "wo3 ma1 ma5"),
    ("我朋友", "wo3 peng2 you5"),
    ("同学们", "tong2 xue2 men5"),
    ("王先生", "wang2 xian1 sheng5"),
    ("孩子", "hai2 zi5"),
    ("爷爷", "ye2 ye5"),
    ("姐姐", "jie3 jie5"),
    ("我同事", "wo3 tong2 shi4"),
    ("医生", "yi1 sheng1"),
    ("经理", "jing1 li3"),
)

TIMES: tuple[Entry, ...] = (
    ("今天", "jin1 tian1"),
    ("明天", "ming2 tian1"),
    ("昨天", "zuo2 tian1"),
    ("每天", "mei3 tian1"),
    ("早上", "zao3 shang5"),
    ("晚上", "wan3 shang5"),
    ("下午", "xia4 wu3"),
    ("中午", "zhong1 wu3"),
    ("周末", "zhou1 mo4"),
    ("明年", "ming2 nian2"),
    ("去年", "qu4 nian2"),
    ("现在", "xian4 zai4"),
    ("常常", "chang2 chang2"),
    ("已经", "yi3 jing1"),
    ("星期天", "xing1 qi1 tian1"),
    ("下个月", "xia4 ge4 yue4"),
)

MODALS: tuple[Entry, ...] = (
    ("", ""),
    ("想", "xiang3"),
    ("要", "yao4"),
    ("会", "hui4"),
    ("不想", "bu4 xiang3"),
    ("不会", "bu4 hui4"),
    ("没有", "mei2 you3"),
    ("应该", "ying1 gai1"),
    ("可以", "ke3 yi3"),
    ("能", "neng2"),
    ("不能", "bu4 neng2"),
    ("喜欢", "xi3 huan5"),
    ("一定", "yi1 ding4"),
)

VERB_PHRASES: tuple[Entry, ...] = (
    ("吃饭", "chi1 fan4"),
    ("吃米饭", "chi1 mi3 fan4"),
    ("吃面包", "chi1 mian4 bao1"),
    ("吃苹果", "chi1 ping2 guo3"),
    ("吃鱼", "chi1 yu2"),
    ("吃牛肉", "chi1 niu2 rou4"),
    ("吃火锅", "chi1 huo3 guo1"),
    ("喝水", "he1 shui3"),
    ("喝茶", "he1 cha2"),
    ("喝咖啡", "he1 ka1 fei1"),
    ("喝牛奶", "he1 niu2 nai3"),
    ("喝啤酒", "he1 pi2 jiu3"),
    ("看书", "kan4 shu1"),
    ("看电影", "kan4 dian4 ying3"),
    ("看电视", "kan4 dian4 shi4"),
    ("看报纸", "kan4 bao4 zhi3"),
    ("听音乐", "ting1 yin1 yue4"),
    ("听歌", "ting1 ge1"),
    ("学汉语", "xue2 han4 yu3"),
    ("学英语", "xue2 ying1 yu3"),
    ("说汉语", "shuo1 han4 yu3"),
    ("写汉字", "xie3 han4 zi4"),
    ("写作业", "xie3 zuo4 ye4"),
    ("做作业", "zuo4 zuo4 ye4"),
    ("做饭", "zuo4 fan4"),
    ("做菜", "zuo4 cai4"),
    ("买衣服", "mai3 yi1 fu5"),
    ("买手机", "mai3 shou3 ji1"),
    ("买东西", "mai3 dong1 xi5"),
    ("买书", "mai3 shu1"),
    ("买票", "mai3 piao4"),
    ("去学校", "qu4 xue2 xiao4"),
    ("去公司", "qu4 gong1 si1"),
    ("去医院", "qu4 yi1 yuan4"),
    ("去商店", "qu4 shang1 dian4"),
    ("去公园", "qu4 gong1 yuan2"),
    ("去北京", "qu4 bei3 jing1"),
    ("去上海", "qu4 shang4 hai3"),
    ("去机场", "qu4 ji1 chang3"),
    ("回家", "hui2 jia1"),
    ("回学校", "hui2 xue2 xiao4"),
    ("回国", "hui2 guo2"),
    ("来我家", "lai2 wo3 jia1"),
    ("来中国", "lai2 zhong1 guo2"),
    ("坐地铁", "zuo4 di4 tie3"),
    ("坐飞机", "zuo4 fei1 ji1"),
    ("坐火车", "zuo4 huo3 che1"),
    ("开车", "kai1 che1"),
    ("开会", "kai1 hui4"),
    ("打电话", "da3 dian4 hua4"),
    ("打篮球", "da3 lan2 qiu2"),
    ("踢足球", "ti1 zu2 qiu2"),
    ("游泳", "you2 yong3"),
    ("跑步", "pao3 bu4"),
    ("爬山", "pa2 shan1"),
    ("唱歌", "chang4 ge1"),
    ("跳舞", "tiao4 wu3"),
    ("睡觉", "shui4 jiao4"),
    ("上班", "shang4 ban1"),
    ("上课", "shang4 ke4"),
    ("工作", "gong1 zuo4"),
    ("学习", "xue2 xi2"),
    ("洗衣服", "xi3 yi1 fu5"),
    ("洗澡", "xi3 zao3"),
    ("找朋友", "zhao3 peng2 you5"),
    ("等朋友", "deng3 peng2 you5"),
    ("给朋友写信", "gei3 peng2 you5 xie3 xin4"),
    ("跟朋友聊天", "gen1 peng2 you5 liao2 tian1"),
    ("给妈妈打电话", "gei3 ma1 ma5 da3 dian4 hua4"),
    ("看朋友", "kan4 peng2 you5"),
)

PLACES: tuple[Entry, ...] = (
    ("学校", "xue2 xiao4"),
    ("公司", "gong1 si1"),
    ("医院", "yi1 yuan4"),
    ("图书馆", "tu2 shu1 guan3"),
    ("公园", "gong1 yuan2"),
    ("商店", "shang1 dian4"),
    ("饭馆", "fan4 guan3"),
    ("北京", "bei3 jing1"),
    ("上海", "shang4 hai3"),
    ("机场", "ji1 chang3"),
    ("超市", "chao1 shi4"),
    ("银行", "yin2 hang2"),
    ("教室", "jiao4 shi4"),
    ("火车站", "huo3 che1 zhan4"),
    ("地铁站", "di4 tie3 zhan4"),
)

PLACE_VERBS: tuple[Entry, ...] = (
    ("工作", "gong1 zuo4"),
    ("学习", "xue2 xi2"),
    ("吃饭", "chi1 fan4"),
    ("买东西", "mai3 dong1 xi5"),
    ("等你", "deng3 ni3"),
    ("看书", "kan4 shu1"),
    ("睡觉", "shui4 jiao4"),
    ("玩", "wan2"),
    ("上班", "shang4 ban1"),
    ("打电话", "da3 dian4 hua4"),
    ("开会", "kai1 hui4"),
)

NOUNS: tuple[Entry, ...] = (
    ("书", "shu1"),
    ("手机", "shou3 ji1"),
    ("电脑", "dian4 nao3"),
    ("衣服", "yi1 fu5"),
    ("房间", "fang2 jian1"),
    ("朋友", "peng2 you5"),
    ("老师", "lao3 shi1"),
    ("汉语", "han4 yu3"),
    ("工作", "gong1 zuo4"),
    ("学校", "xue2 xiao4"),
    ("公司", "gong1 si1"),
    ("车", "che1"),
    ("茶", "cha2"),
    ("咖啡", "ka1 fei1"),
    ("菜", "cai4"),
    ("天气", "tian1 qi4"),
    ("老板", "lao3 ban3"),
    ("电影", "dian4 ying3"),
    ("手表", "shou3 biao3"),
    ("鞋", "xie2"),
)

ADJECTIVES: tuple[Entry, ...] = (
    ("很贵", "hen3 gui4"),
    ("很好", "hen3 hao3"),
    ("很大", "hen3 da4"),
    ("很小", "hen3 xiao3"),
    ("很新", "hen3 xin1"),
    ("很旧", "hen3 jiu4"),
    ("不错", "bu4 cuo4"),
    ("太贵了", "tai4 gui4 le5"),
    ("不太好", "bu4 tai4 hao3"),
    ("很漂亮", "hen3 piao4 liang5"),
    ("非常好", "fei1 chang2 hao3"),
    ("有点贵", "you3 dian3 gui4"),
    ("很有名", "hen3 you3 ming2"),
    ("特别好", "te4 bie2 hao3"),
)

COMPLEMENT_VERBS: tuple[Entry, ...] = (
    ("跑", "pao3"),
    ("说", "shuo1"),
    ("写", "xie3"),
    ("唱", "chang4"),
    ("吃", "chi1"),
    ("睡", "shui4"),
    ("起", "qi3"),
    ("做", "zuo4"),
    ("来", "lai2"),
    ("走", "zou3"),
    ("开", "kai1"),
    ("学", "xue2"),
)

COMPLEMENT_ADJECTIVES: tuple[Entry, ...] = (
    ("很快", "hen3 kuai4"),
    ("很好", "hen3 hao3"),
    ("很慢", "hen3 man4"),
    ("很早", "hen3 zao3"),
    ("很晚", "hen3 wan3"),
    ("很多", "hen3 duo1"),
    ("非常好", "fei1 chang2 hao3"),
    ("不太好", "bu4 tai4 hao3"),
    ("很认真", "hen3 ren4 zhen1"),
    ("很高兴", "hen3 gao1 xing4"),
)

COUNTED: tuple[tuple[Entry, tuple[Entry, ...]], ...] = (
    (("一本书", "yi1 ben3 shu1"), (("买了", "mai3 le5"), ("看了", "kan4 le5"), ("写了", "xie3 le5"), ("卖了", "mai4 le5"))),
    (("六本书", "liu4 ben3 shu1"), (("买了", "mai3 le5"), ("看了", "kan4 le5"), ("要了", "yao4 le5"))),
    (("两杯茶", "liang3 bei1 cha2"), (("喝了", "he1 le5"), ("买了", "mai3 le5"), ("要了", "yao4 le5"))),
    (("八杯咖啡", "ba1 bei1 ka1 fei1"), (("喝了", "he1 le5"), ("买了", "mai3 le5"), ("要了", "yao4 le5"))),
    (("三个苹果", "san1 ge4 ping2 guo3"), (("吃了", "chi1 le5"), ("买了", "mai3 le5"), ("要了", "yao4 le5"))),
    (("五个面包", "wu3 ge4 mian4 bao1"), (("吃了", "chi1 le5"), ("买了", "mai3 le5"), ("卖了", "mai4 le5"))),
    (("一件衣服", "yi1 jian4 yi1 fu5"), (("买了", "mai3 le5"), ("卖了", "mai4 le5"), ("找了", "zhao3 le5"))),
    (("一双鞋", "yi1 shuang1 xie2"), (("买了", "mai3 le5"), ("卖了", "mai4 le5"), ("找了", "zhao3 le5"))),
    (("一台电脑", "yi1 tai2 dian4 nao3"), (("买了", "mai3 le5"), ("卖了", "mai4 le5"), ("要了", "yao4 le5"))),
    (("四张票", "si4 zhang1 piao4"), (("买了", "mai3 le5"), ("卖了", "mai4 le5"), ("要了", "yao4 le5"))),
    (("两个朋友", "liang3 ge4 peng2 you5"), (("找了", "zhao3 le5"), ("看了", "kan4 le5"))),
)

GENERATED_COUNT = 300
GENERATION_SEED = 2025
GENERATION_ATTEMPTS = 3000
MIN_EDIT_DISTANCE = 3


def _join(*parts: Entry) -> Entry:
    return "".join(h for h, _ in parts), " ".join(p for _, p in parts if p)


def _lexical_chain(pinyin: str) -> bool:
    tones = [int(p[-1]) for p in pinyin.split()]
    return any(tones[i : i + 3] == [3, 3, 3] for i in range(len(tones) - 2))


def _edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _candidate(rng: random.Random) -> Entry:
    zai: Entry = ("在", "zai4")
    de: Entry = ("的", "de5")
    ma: Entry = ("吗", "ma5")
    de_c: Entry = ("得", "de5")
    subj = rng.choice(SUBJECTS)
    family = rng.randrange(8)
    if family == 0:
        return _join(subj, rng.choice(TIMES), rng.choice(MODALS), rng.choice(VERB_PHRASES))
    if family == 1:
        return _join(rng.choice(TIMES), subj, rng.choice(MODALS), rng.choice(VERB_PHRASES))
    if family == 2:
        return _join(subj, zai, rng.choice(PLACES), rng.choice(PLACE_VERBS))
    if family == 3:
        return _join(subj, de, rng.choice(NOUNS), rng.choice(ADJECTIVES))
    if family == 4:
        noun, verbs = rng.choice(COUNTED)
        return _join(subj, rng.choice(TIMES), rng.choice(verbs), noun)
    if family == 5:
        return _join(subj, rng.choice(MODALS), rng.choice(VERB_PHRASES), ma)
    if family == 6:
        return _join(subj, rng.choice(COMPLEMENT_VERBS), de_c, rng.choice(COMPLEMENT_ADJECTIVES))
    return _join(rng.choice(TIMES), subj, zai, rng.choice(PLACES), rng.choice(PLACE_VERBS))


def generate_sentences(count: int, reserved: set[str], seed: int = GENERATION_SEED) -> tuple[Entry, ...]:
    rng = random.Random(seed)
    chosen: list[Entry] = []
    for _ in range(GENERATION_ATTEMPTS):
        hanzi, pinyin = _candidate(rng)
        if not 5 <= len(hanzi) <= 12 or len(pinyin.split()) != len(hanzi) or _lexical_chain(pinyin):
            continue
        if any(_edit_distance(hanzi, other) < MIN_EDIT_DISTANCE for other in reserved):
            continue
        if any(_edit_distance(hanzi, other) < MIN_EDIT_DISTANCE for other, _ in chosen):
            continue
        chosen.append((hanzi, pinyin))
        if len(chosen) == count:
            break
    return tuple(chosen)


def _held_out_hanzi() -> set[str]:
    from .benchmark import BENCH_SENTENCES
    from .curriculum import get_curriculum

    return {text for _, text, _ in BENCH_SENTENCES} | {item.hanzi for item in get_curriculum()}


TRAIN_SENTENCES: tuple[tuple[str, str], ...] = HANDWRITTEN_SENTENCES + generate_sentences(
    GENERATED_COUNT, _held_out_hanzi() | {h for h, _ in HANDWRITTEN_SENTENCES}
)
