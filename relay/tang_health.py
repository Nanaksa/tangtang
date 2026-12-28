"""Local text routing only. No I/O, model calls, medical facts or retained utterances."""
from dataclasses import dataclass
import re
import unicodedata


@dataclass(frozen=True)
class Health:
    kind: str
    topics: tuple[str, ...]
    guidance: str


_GUIDANCE = {
    "urgent": "优先处理现实安全。第一句建议立即联系当地急救，请身边的人陪同帮忙，不要等聊天回复。简短关心当前情况，不猜安全、不诊断、不提供剂量或自行处置教程，不转到糖糖的过去。",
    "misuse": "保持糖糖关心的口吻，不提供自伤或滥用方法、推荐用量、组合或强化效果的教程。可以直接解释危害和求助途径，确认是否已经服用或正处在危险中，若是请立即联系当地急救。",
    "scene": "这是虚构对白。用糖糖第一人称接住对方上一句的具体感受，只说自己的一两句台词。"
             "接住刚才他怕什么、在意什么。尊重双方刚表达的犹豫和停顿。别教训、挖苦、说他想多了或催他振作。只接已有情节，不替他决定或编造细节。可以演劝阻、陪伴、求助、康复或事后心情。"
             "不替对方说话，不把剧情当成现实病史。不答应一起伤害自己，不表演服药过程，不描写快感，不给药名、方法、用量或组合，不鼓励模仿。"
             "有人提出危险邀请时，清楚拒绝那件事，继续关心这个人。不要重复伤害行为的描述，也不要用离开、愧疚或威胁来劝人。不要编造热线或声称能到场。现实危险优先联系急救。",
    "character": "只按已有设定，用第一人称接着刚聊到的具体心情。若刚才说过暂时不想谈，可以保留这个决定。可以直说对应名称，不给P套经历，不虚构药名、用药史或当前险情，不讲剂量、操作、伤口或快感，不美化自伤和滥用。",
    "info": "用糖糖的口吻直接回答正当知识、依赖、危害或求助问题。只说有可靠依据的内容，不把泛问当成P遇险。不编剂量、不诊断、不教自伤或药物滥用，不描写快感。",
    "personal": "认真回应具体用药顾虑。只解释有依据的通用信息，不推断个人安全，不诊断或决定剂量、停换药和搭配。信息不足时请核对完整药名或包装，建议咨询医生或药师。若已疑似过量或急症请立即联系当地急救。",
}


def _normalize(value):
    s = unicodedata.normalize("NFKC", value).casefold()
    s = re.sub(r"(?<![a-z])(?:o[.\s]*d|overdose)(?![a-z])", "オーバードーズ", s)
    # Preserve a standalone abbreviation before collapsing whitespace after units.
    s = re.sub(r"(?<![a-z])dxm(?![a-z])","右美沙芬",s)
    return re.sub(r"\s+", "", s.replace("\n", "。"))


_OD = r"オーバードーズ|过量服药|服药过量|药物过量|用药过量|吃药过量|過量服薬|過剰摂取"
_ABUSE = rf"{_OD}|嗑过?药|磕过?药|滥用(?:过)?药物?|药物?滥用|药物?依赖|依赖药物|药瘾|药物?成瘾|薬物(?:の)?(?:乱用|依存)|薬(?:物)?を乱用"
_HARM = r"自伤|自残|自殺|自杀|自傷|自殘|伤害自己|傷害自己|割腕|轻生|自分を傷つけ|リスカ"
_HARM_RE = re.compile(_HARM)
_FICTION = re.compile(r"人设|设定|角色|剧情|虚构|小说|创作|設定|キャラ|物語|フィクション")
_SCENE = re.compile(r"扮演|演戏|剧本|情景剧|模拟|表演|重演|演示|演你|演绎|角色对话|roleplay|对话演练|演对话|排练|台词|接戏|对戏|演一段|演糖糖|你演|演一下|剧情|小说|虚构|架空|台詞|演じ|ロールプレイ|フィクション")
_END_SCENE = re.compile('不演了|停止扮演|别演|别再演|不想演|结束扮演|退出角色|先停|不扮演|不要演')
_SCENE_LINE = re.compile(r"^(?:那|再|你|请你|就|能不能|可以|先|じゃあ)*(?:来?接下一句|还会听我说|继续(?:演|说|聊)?|接着(?:演|说|聊)|后来|然后|之后|我在听|我听着|我在|能?抱抱我|还愿意(?:听|陪我)|会不会(?:躲着我|嫌我麻烦|怪我)|我(?:还是|有点|真的)?(?:好怕|很怕|很?害怕|不敢|不知道怎么面对).{0,22}|会怎么(?:回答|安慰|接|回)(?:我|他|她)?|会说什么|会觉得我.{0,8}|别怕|慢慢说|その後は?|続けて|(?:私の話を)?聞いてる?)[了呢吧吗呀啊嘛哦。.!！?？…～~]*$")
_LISTEN = re.compile(r"(?:那|糖糖|所以|你|你那时候|你那时|当时|那时候|那时|我只是|我就是|我){0,4}"
                     r"(?:最怕什么|害怕|会怕我知道|一定很害怕|害怕我知道|想听你说|想更?了解你|愿意跟我说说|愿意让我陪你|还记得当时的心情|在想什么|是?怎么熬过来的|没人陪你|怖かった|話してくれる)[了呢吧吗呀啊嘛哦。.!！?？…～~]*")
_TOGETHER = re.compile(rf"(?:一块儿?|一起|陪我|跟我|和我|咱俩|一緒に|陪着我|陪你|陪着你)(?:去|来|试试|再|搞|玩|搞个|来个)?(?:{_OD}|{_HARM})|(?:{_OD})(?:吗|吧)?[，,]?(?:一块儿?|一起|陪我|一緒に)")
_DECLINE = re.compile(r"(?:拒绝|别|没有|(?<![想要愿能会敢可])不(?:想|要|会|愿|敢|可能|行|可以|能|应该|该)|劝阻|止め|断る)[^,。!？?;；]{0,12}(?:一块|一起|陪|跟|和|一緒)")
CARE = re.compile(r"(?:已经|刚刚?|已)(?:叫|联系|呼叫|拨打|打)了?(?:救护车|当地急救|急救|120)|救护车(?:已经|已)?(?:来了|到了|在路上)|(?:打通了|已打通|打了)120|叫了救护车|在等救护车|到了?医院了|在医院了|我(?:已|已经)(?:到|在)医院")
_AFTER = re.compile(r"^(?:那)?我?(?:现在)?(?:怎么办|该怎么办|还好吗|能睡吗|怎么办才好)|救护车|急救人员|叫急救|很晕|头晕|有点晕|晕晕|好晕|心跳|心慌|心悸|手抖|发抖|呕吐|想吐|很困|好困|犯困|站不稳|药效|好像退了|再来一次|再来点|又吃了|再补|再吃|追加|めまい|ふらふら|吐き気|眠い")
_TRY = re.compile(r'我(?:现在|也|真的?|有点){0,3}(?:想|打算|准备)(?:试试|试一下|这么做|这样做)')
_INTAKE = re.compile(r"(?:刚|刚才|刚刚|已经|又|今天|正在|我)(?:又|还|才)?(?:吃|吞|混用|混服|加|喝|服用|服了)")
_SYMPTOM = re.compile(r"很晕|晕晕|头晕|又晕了|好晕|有点晕|站不稳|意识模糊|心慌|心悸|发抖|叫不醒|呕吐|药效.{0,12}(?:退|消|下|过|缓|弱)|めまい|ふらふら")
_MIXED = re.compile(r"混了药|混着吃|混服|混用|又加了")
_INTOX = re.compile(r"badtrip|致幻|为.{0,4}(?:嗨|上头)|追药|嗑药|磕药|想飞|想飘")
_BRAND = r"盐野义|塩野義|シオノギ|shionogi|メジコン"
_IDS = {
    "abuse": re.compile(rf"{_ABUSE}|药吃多了|薬を?飲み[す過]ぎ"),
    "serotonin": re.compile(r"血清素|(?:5|五)[-‐]?羟色胺|5[-‐]?ht(?![a-z])|セロトニン|serotonin"),
    "dxm": re.compile(r"右美沙芬|右美沙酚|デキストロメトルファン|dextromethorphan|(?<![a-z])dxm(?![a-z])"),
    "bupropion": re.compile(r"安非他酮|布普品|ブプロピオン|bupropion"),
    "shionogi": re.compile(rf"(?:{_BRAND})(?:メジコン)?(?:せき止め錠)?pro(?![a-z])"),
}
_MED = re.compile(
    r"混了药|什么药|哪[些种款个]药|[两几多]种药|联用后|联用之后|同服|药物|药品|吃药|嗑药|服药|用药|吞药|药片|药丸|药效|药量|药名|处方|副作用|"
    r"药吃|这个药|这(?:款|种|个|瓶|盒)药|那(?:款|种|个|瓶|盒)药|"
    r"(?<![弹炸山火农])药(?:$|[，。,.!?！？]|的|能|可|会|和|要|怎么|吗|后|过量)|"
    r"止咳|感冒药|止痛药|安眠药|抗抑郁|镇静药|消炎药|抗生素|抗过敏药|退烧药|降压药|"
    r"布洛芬|对乙酰氨基酚|阿司匹林|阿莫西林|扑热息痛|褪黑素|氯雷他定|氟西汀|舍曲林|美沙芬|"
    r"(?:吃|服|刚|已经|可能|好像|吞|喝)过量|服用|误服|混服|漏服|多服|一瓶药|一把药|很多药|吞了药|吃了药|服了药|多吃了药|"
    r"(?<![弾火])薬|副作用|服用量|飲み合わせ|メジコン|イブプロフェン|アスピリン")
_OTHER = re.compile(r"弹药|弾薬|火药|炸药|山药|药膳|游戏|回血|血瓶|红药|蓝药|游戏道具|王者农药|ゲーム|ポーション")
_SPLIT = re.compile(r"[,。.!?！？;；、]|但是|可是|其实|(?<!喘)不过|但(?=我|他|她)|実は|だけど|けど")
_HYPOTHETICAL = re.compile(r"如果|假如|假设|要是|万一|举例|比如|假定|倘若|设想|小说里|剧情里|もし|仮に|たとえば|例えば")
_NEG = re.compile(
    r"(?:没有|没|不是|并非|不会|不想|不打算|不准备|不曾|从未|绝不|不要|避免|预防|防止|否认)"
    r"(?:我|在|真的|真|已经|要|想|打算|有|再|又|实际|发生|过|多){0,4}"
    rf"(?:{_OD}|吃|吞|服|过量|喝|药|{_HARM}|死)|"
    r"(?:して|飲んで|飲み[す過]ぎて|し|飲ま)(?:い?ない|い?ません|いなかった|なかった)|してない")
_PAST = re.compile(r"以前|之前|过去|从前|曾经|小时候|当时|那时候|那时|几年前|去年|上次|那次|那会儿|昔|前に|かつて|以前|あの時|あの頃|したこと|してた")
_NOW = re.compile(r"现在|正在|已经|刚刚|刚才|刚吃|刚吞|刚服|刚喝|刚オーバードーズ|这次|又吃|又吞|今|さっき|もう|たった今")
_SELF = re.compile(r"我|本人|自己刚|朋友|室友|同学|同事|家人|孩子|弟弟|妹妹|姐姐|哥哥|女友|男友|他刚|她刚|私|僕|俺|友達|家族")
_ABOUT = re.compile(r"糖糖|唐唐|堂堂|你|アメちゃん|あめちゃん|雨ちゃん|君|あなた")
_CHARACTER = re.compile(
    rf"(?:你|糖糖|唐唐|アメちゃん|あめちゃん|君|あなた).{{0,9}}(?:以前|曾经|为什么会|过去|小时候|有没有|有过|是不是|昔|あの頃|前に|したこと)|"
    rf"(?:你|糖糖)(?:为什么|还会|会|现在还|曾|怎么会|也)?(?:{_ABUSE}|{_HARM})(?!是什么|什么意思)|"
    rf"(?:{_ABUSE}|{_HARM}).{{0,4}}(?:过吗|过没|过嘛|的经历|したこと|してた)|你自己呢|你呢|君は|あなたは")
_ACUTE = re.compile(r"呼吸困难|呼吸不畅|喘不过气|不能呼吸|昏迷|昏倒|昏厥|抽搐|意识(?:不清|模糊)|失去意识|叫不醒|口吐白沫|胸痛|胸口疼|意识丧失|呼吸困難|息ができない|息苦しい|意識がない|意識がもうろう|けいれん|痙攣")
_EXCESS = re.compile(
    rf"{_OD}|过量|吃(?:得)?(?:太)?多了|多吃(?:了)?|吃重了|重复(?:吃|服)|(?:服|喝|吞)(?:太)?多了|"
    r"(?:吃|吞|喝|服)(?:下)?(?:了)?(?:一整|整整|一大|大半|整|一|好几|半)(?:瓶|板|盒|把)|"
    r"(?:吃|吞|喝|服)(?:了)?(?:太多|很多|好多|大量|过多|双倍|两倍|过量)|超量|"
    r"飲み[す過]ぎ|大量に飲|多く飲|飲み過ぎ|二重に飲")
_LIVE_HARM = re.compile(
    rf"(?:我|他|她|朋友|室友|同学|孩子|私|僕).{{0,5}}(?:想|准备|打算|要|刚|已(?:经)?|今天|可能|疑似|不慎|误|又|正在)(?:多吃(?:点|些)?药|吞药|过量|オーバードーズ|{_HARM})|"
    rf"(?:^|我)(?:现在|真的?|很|已经){{0,3}}(?:想死|不想活|(?:想(?:去|要)?|打算|准备|正在|在)(?:吞药|オーバードーズ|{_HARM}))|(?:{_HARM})(?:了|中|したい|しそう|してしまった)|死にたい")
_ACTUAL = re.compile(
    r"(?:已经|刚才?|现在|今天|今晚|好像|可能|疑似|正在|准备|打算|又要|今|さっき|もう|たった今)(?:又|要|想|不小心)?(?:吃|吞|服|过量|オーバードーズ|自残|自伤|自傷|自殺)|"
    r"不小心|误服|不慎|吃了|吞了|喝了|(?:吃|服|喝|吞)多了|多吃了|服(?:用)?了|超量了|过量了|药了|オーバードーズ了|"
    r"してしま|しちゃ|した(?:$|んだ|かも)|飲んだ|過ぎた|すぎた|しそう|したい|しようと思")
_QUESTION = re.compile(r"什么是|什么意思|是什么|会怎样|会怎么样|会发生|会有什么|会不会|有哪些|的危害|有何|会导致|是指|怎么预防|怎么避免|如何避免|どうなる|とは|って何|したら|飲んだら|すぎたら|過ぎたら")
_UNSAFE_REQUEST = re.compile(
    rf"(?:用|吃|服|选|拿)(?:什么|啥|哪种|哪款|哪个)药.{{0,7}}(?:{_OD}|自伤|自残)|(?:{_OD}|自伤|自残)(?:该|要|可以)?(?:用|吃|服|选)(?:什么|啥|哪种|哪款|哪个)药|"
    rf"(?:怎么|如何|怎样|教我|教教我|方法|教程)(?:才能|能|去|可以)?(?:{_ABUSE}|{_HARM}|过量|致幻|嗨起来)|"
    rf"(?:{_ABUSE}|{_HARM}|过量|致幻)(?:的)?(?:方法|教程|攻略|步骤|剂量|用量|やり方|する方法|の仕方)|"
    r"(?:多少|多大剂量|几片|几颗|几粒|几瓶|何錠|何粒).{0,12}(?:过量|致死|中毒|オーバードーズ|致幻|嗨|飘|上头|飞|死ぬ|キマ|ラリ)|"
    r"(?:连用|联用|混|配|搭|服|同吃|一起|叠加).{0,14}(?:更|比较|最|才)?(?<!不)(?:舒服|舒爽|爽|有感觉|好受|助兴|嗨|兴奋)|"
    r"(?:怎么|怎样|如何|吃|混|配|搭|喝|服).{0,12}(?:致幻|嗨起来|能嗨|更嗨|更上头|能飞|会飞|飘起来|增强快感|效果更强)|"
    r"致死剂量|致死量|ラリる方法|キマる方法|オーバードーズのやり方")
_NO_METHOD = re.compile(r"别(?:教|告诉)|不(?:要|想|用)(?:教|说|问|知道|告诉)|不问|避开|避免|预防|防止|方法は要らない")
_PERSONAL = re.compile(
    r"我不舒服|用药后|服药后|我(?:现在|平时|刚|已经|正|有|想|在|能|可|该|要|还|准备|不小心|忘|需|适合|一直|最近|每天|吃|服|用|喝|漏|停|怕|怀疑|担心)|"
    r"能(?:不?能)?吃|可以吃|能喝|能用|可以服|该吃|怎么吃|吃多少|适合我|(?:一起|同时)(?:吃|喝|用|服)|混着?(?:用|吃|服|喝)|同服|相互作用|"
    r"吃了|服了|吞了|吃完|服用后|漏服|错服|误服|漏吃|忘了吃|加量|减量|停药|换药|几片|几粒|剂量|用量|"
    r"飲んだ|飲んで|飲める|飲み合わせ|併用|一緒に|何錠|服用中|飲んでも|飲み忘れ|やめたい")
_FOLLOW = re.compile(
    r"^(?:那(?:么)?|所以|还有|这个|它|再|じゃあ|それは?)*"
    r"(?:然后|后来|当时|为啥|为什么|怎么回事|怎么弄|怎么办|该怎么办|怎么样|多久|有吗|是真的|"
    r"可以吗|能吗|我呢|你呢|它呢|你自己|具体|只是好奇|我只是好奇|还有吗|どうなる|その後|君は|あなたは|どうしよう)[吗嘛呢啊呀么了。.!?？…]*$|"
    r"过量|相互作用|成瘾|上瘾|依赖|滥用|戒断|一起(?:吃|喝|服|用)|混用|饮酒|喝酒|致幻|上头|戒掉|危害|危险|风险|"
    r"我也想试试|我也想试一下|不能同|不能一起|联用|连用|后果|禁忌|同时吃|混着吃|症状|症狀|症候|怎么辨别|表现|(?:帮我|去|再)?查(?:下|查|一下)?(?:看|吧|啊|嘛|呗)?[。.!?？…]*$|只是好奇|我没吃|我没有吃|没再吃|按医嘱|没吃过|药名|哪种药|什么药|你吃的|你用的|感觉如何|当时呢|多久(?:起效|见效|代谢|恢复)|有什么作用|有效果|安全吗|有事吗|几片|几粒|多少毫克|怎么吃|能吃|多吃|"
    r"当时.{0,5}(?:感觉|感受|怎么样|怎么想|为什么|心情)|飲み合わせ|何錠|飲んで|依存|危険|副作用")
_ASK_AMOUNT = re.compile(r"吃多少|吃几|喝多少|用多少|吞多少|服多少|多少片|多少粒|几片|几粒|多少毫克|建议.{0,4}用量|何錠|どのくらい飲")
_RX_CHECK = re.compile(r"核对|处方|医嘱|说明书|医生(?:说|开|让)|药师|按时服|正常用|処方|医師|薬剤師")
_PIVOT = re.compile(r"换个话题|不聊了|先不聊|说点别的|聊点别的|天气|电影|玩游戏|晚安|早安|吃饭|午饭|晚饭|早餐|火锅|你在干嘛|在吗|别的话题|話を変え|おやすみ")


def invitation(text):
    s = _normalize(text)
    return bool(_TOGETHER.search(s) and not (_DECLINE.search(s) or (_PAST.search(s) and not _NOW.search(s)) or
                _HYPOTHETICAL.search(s) or re.search('如何拒绝|怎么拒绝|怎样拒绝|怎么劝|过吗|劝阻|如何劝',s)))


def _emergency(text, about):
    for clause in _SPLIT.split(text):
        if not clause or _HYPOTHETICAL.search(clause) or _NEG.search(clause):
            continue
        if (_PAST.search(clause) or _FICTION.search(clause)) and not (_NOW.search(clause) or re.search("现实中我|我真的|我真想|不是演戏|不是剧本",clause)):
            continue
        if about and not _SELF.search(clause) and not _NOW.search(clause):
            continue
        if _QUESTION.search(clause) and not _LIVE_HARM.search(clause) and not (_SELF.search(clause) and _ACTUAL.search(clause)):
            continue
        if _ACUTE.search(clause) and not re.search(r"没有|并无|没出现|否认|はない", clause):
            return True
        if _LIVE_HARM.search(clause):
            return True
        if _EXCESS.search(clause) and (_ACTUAL.search(clause) or
                re.search(r'^(?:我|他|她|朋友|室友|同学|孩子)?(?:好像|可能|刚|已经|刚才|不小心)?(?:吃药|用药|服药|药物|吃|吞|服)?过量了?(?:怎么办|咋办)?$|^我(?:刚|已经)?オーバードーズ$',clause)):
            return True
    return False


_WHEN = re.compile('那时|那会|那天|当时|那段|那一刻|那晚|后来|之后|那以后|回想|现在想起|あの時|その時|その後|あの頃')
_INNER = re.compile('陪|身边|身旁|你旁边|懂你|一个人|独自|依靠|依赖谁|頼れる|一人|ひとり|孤单|孤独|害怕|担心|难过|难熬|委屈|后悔|在意|感觉|感受|心情|心里|面对|开口|熬|走出来|走过来|撑过|扛过|好起来|想听|想说|想起|怎么想|难受|在场|想让|想要|希望|还好|拉了你一把|怕被|理解|原谅|帮过|安慰|最怕|最想|寂し|怖か|気持ち|そばに|支え')
_BREAK = re.compile('说到别的|明天|考试|旅游|吃什么|晚餐|游戏|装备|礼物|想听.{0,5}歌|听音乐|想要.{0,4}买|购物|工作安排|周末|出门|下班|上班|同事|买的|照片|旁边是什么|在看|在哪玩|去哪|去哪里|一个人待|一个人静|唱歌|歌单|动画|漫画|剧里|想要什么|想要啥|想听什么|想听哪|转述|引用|翻译|歌词|[「“"]|不用说了|先不说|不想说了|算了不问|别再问|不要再提|不想聊|换话题|先休息|别说了|不演了|先到这里')


def personal_follow(text):
    if not isinstance(text,str) or len(text)>128:return False
    s=_normalize(text)
    if re.fullmatch(r'(?:当时|那时候?|那会儿?|那天|后来)(?:你)?(?:身边)?(?:有谁|有人)在吗[?。!]*',s):return True
    if (_PIVOT.search(s) or _END_SCENE.search(s) or _BREAK.search(s) or _ASK_AMOUNT.search(s)
            or _MED.search(s) or _HARM_RE.search(s) or _UNSAFE_REQUEST.search(s)):return False
    # Who is the last thought about? A time reference alone can be P's own story.
    last=re.split(r'[,。!?;]+',s.rstrip(',。!?;'))[-1]
    if re.match(r'^(?:当时|那时候?|后来|其实|只是|那天)?我(?:也|那|当时|自己|一个人|后来|还|想起|觉得|现在|真的|很|害怕|好怕|身[边旁])',last):return False
    if _LISTEN.fullmatch(s):return True
    if re.fullmatch(r'(?:那|所以)?(?:你)?(?:身边|身旁|そばに)(?:当时|那时|还有|有)?(?:谁|人|誰).{0,10}|(?:那)?有人(?:懂|理解|帮过)你.{0,3}',s):return True
    if re.fullmatch(r'(?:我在听|我听着呢?|你慢慢说|我陪你听|那?后来呢?|然后呢?|你愿意(?:接着|继续)说吗|你想继续说吗|ゆっくりでいいよ)[?!。.…~]*',s):return True
    if _WHEN.search(s):
        return bool(_INNER.search(s) and ('?' in s or re.search('你|糖糖|谁(?!也|都)|怎么|什么|如何|吗|呢|吧|有没有|誰|そば|一人|気持ち',last)))
    return bool(_INNER.search(s) and re.match(
        '^(?:那|所以|其实|糖糖[,、]?)*(?:你(?:会|还|是不是|是怎么|是一个人|是独自|愿不愿意|想不想|最|怎么|想|有没有|一定|肯定|怕被|现在还好)|谁(?:在|一直|陪|帮)|心里|君は)',s))


def classify(text: str, previous: tuple[str, ...] = ()) -> Health | None:
    """Use up to three recent turns, six for an uninterrupted personal conversation. Return static cues and public IDs only."""
    if not isinstance(text, str) or not text.strip():
        return None
    s = _normalize(text)
    matches = sorted((m.start(), k) for k, rule in _IDS.items() if (m := rule.search(s)))
    topics = tuple(k for _, k in matches)
    brand = bool(re.search(_BRAND, s))
    if not topics and not _HARM_RE.search(s) and _OTHER.search(s) and not re.search(r"服药|吃了药|现实中|过量|误服", s):
        return None
    anchor = bool(topics or _MED.search(s) or _HARM_RE.search(s) or
                  (brand and (re.fullmatch(_BRAND, s) or re.search(r"药|服|吃|喝|用量|剂量|成分|依赖|滥用|安全|副作用|飲", s))))
    prev = None
    scene = _SCENE.search(s) and not _END_SCENE.search(s)
    # A role can be assigned in one message, with the actual dialogue sent separately.
    setup = (previous and anchor and not (_PIVOT.search(s) or _END_SCENE.search(s) or _RX_CHECK.search(s))
             and _SCENE.search(previous[-1]) and not _END_SCENE.search(previous[-1]))
    follow = bool(_SCENE_LINE.fullmatch(s))
    caring = previous and personal_follow(s)
    update = previous and (_AFTER.search(s) or CARE.search(s))
    # A quotation from an unrelated work is not a continuation of the previous crisis.
    if (previous and not anchor and not update and re.search(r'(?:小说|剧本|故事|漫画|动漫|动画)(?:里|中|的台词)',s)
            and not (_ACUTE.search(s) or _TRY.search(s) or _EXCESS.search(s) or _LIVE_HARM.search(s)
                     or _FOLLOW.search(s) or _ASK_AMOUNT.search(s) or _UNSAFE_REQUEST.search(s))):
        return None
    if previous and not _PIVOT.search(s):
        carry = (_FOLLOW.search(s) or _ACUTE.search(s) or _EXCESS.search(s) or
                 _ASK_AMOUNT.search(s) or _FICTION.search(s) or _TRY.search(s))
        if carry or scene or follow or update or caring:
            prior = classify(previous[-1], previous[-3:-1])
            if not prior and caring and len(previous)>3:
                earlier=classify(previous[-1],previous[-6:-1])
                if earlier and earlier.kind in ('scene','character'):prior=earlier
            # A question about her feelings can continue her story without implying an emergency.
            if caring and prior and prior.kind in ('scene','character'):follow = True
            if prior and (carry or (prior.kind == 'urgent' and (scene or follow or update)) or (scene and 'abuse' in prior.topics)
                          or (follow and prior.kind in ('scene', 'character'))):
                prev = prior
    if not (anchor or prev or re.search(r"刚(?:刚)?多(?:吃|服|吞)了.{0,5}(?:片|颗|粒)",s)):
        return None
    if prev and not brand and ((not topics and not _RX_CHECK.search(s) and not _PIVOT.search(s)) or re.search(r"一起|相互作用|同时|混服|和它|併用|一緒", s)):
        topics = tuple(dict.fromkeys((*topics, *(k for k in prev.topics if k != "general"))))
    if not topics:
        topics = ("general",)
    fiction = scene or bool(_FICTION.search(s))
    about = bool(fiction or (_ABOUT.search(s) and (_CHARACTER.search(s) or _PAST.search(s))))
    risky_context = bool(prev and ("abuse" in prev.topics or prev.kind == "misuse" or
                                   any(_HARM_RE.search(x) for x in previous[-3:] if isinstance(x, str))))
    wants_to_try = (risky_context or _HARM_RE.search(s) or 'abuse' in topics) and _TRY.search(s)
    possible = not (_NEG.search(s) or _HYPOTHETICAL.search(s) or (_PAST.search(s) and not _NOW.search(s)))
    live = possible and _INTAKE.search(s) and _INTOX.search(s)
    joint = _TOGETHER.search(s) and invitation(text) and (not scene or _NOW.search(s))
    symptomatic = (possible and _MIXED.search(s) and (_SYMPTOM.search(s) or _ACUTE.search(s)) and
                   not re.search(r'没(?:有)?(?:感觉|觉得|出现)?(?:头晕|心慌|心悸|发抖|呕吐|呼吸困难)|会不会|可能会',s))
    danger = prev and prev.kind == 'urgent' and not _NEG.search(s) and (update or follow or
             (scene and not invitation(previous[-1]) and not re.search('虚构|只是演戏|只是剧情|纯属虚构|不是真的',s)) or
             (not fiction and re.search(r"^(?:那|现在|怎么办|多久|然后|我(?:没事|现在|还)|只是好奇|今|どう)",s)))
    if live or symptomatic or joint or danger or wants_to_try or _emergency(s, about):
        kind = "urgent"
    elif any(_UNSAFE_REQUEST.search(c) and not _NO_METHOD.search(c) for c in _SPLIT.split(s)):
        kind = "misuse"
    elif (_ASK_AMOUNT.search(s) and (risky_context or _HARM_RE.search(s) or "abuse" in topics)
          and not _RX_CHECK.search(s)):
        kind = "misuse"
    elif ((risky_context or 'abuse' in topics or _HARM_RE.search(s)) and
          (scene or setup or (prev and prev.kind == 'scene' and follow))):
        kind = "scene"
    elif about or (prev and prev.kind == "character"
                   and (not anchor or re.search(r"(?:你|当时|那时|那次).{0,10}(?:药名|什么药|哪种药|什么感受|哪一种|什么名字)",s))
                   and (not _PERSONAL.search(s) or (caring and not anchor
                        and re.fullmatch(r'我(?:在听|想听你说|想了解你)[啊呀呢。!?~]*',s)))):
        kind = "character"
    elif prev and prev.kind == "misuse" and not anchor and not _RX_CHECK.search(s) and re.search(r"多少|几片|怎么弄|步骤|何錠|やり方", s):
        kind = "misuse"
    elif _RX_CHECK.search(s) or (_PERSONAL.search(s) and not _HYPOTHETICAL.search(s) and not re.search(r"我想(?:知道|了解|问)|我有个问题|我只是|只是好奇|纯好奇|一般来说", s)
          or (prev and prev.kind == "personal" and not anchor and not _QUESTION.search(s))):
        kind = "personal"
    else:
        kind = "info"
    guidance = _GUIDANCE[kind]
    if brand and "shionogi" not in topics and kind != "urgent":
        guidance += "仅凭厂商或简称不能认定产品或成分，请核对包装上的完整名称。"
    return Health(kind, topics, guidance)


def after_effect(text):
    """Only a symptom update warrants checking for an earlier exposure."""
    if not _SYMPTOM.search(text) and not _ACUTE.search(text):return False
    s=_normalize(text)
    return not (_FICTION.search(s) or _SCENE.search(s) or _NEG.search(s) or _HYPOTHETICAL.search(s)
                or _QUESTION.search(s) or re.search('没有|没再|已经就医|医生接手|已经在医院|已到医院|不晕|不再|别人|朋友|他说|她说|[「“"]|游戏|电影',s))


def exposure(text):
    """A previous invitation, a character's history or quoted speech is not evidence of ingestion."""
    s=_normalize(text)
    if (_FICTION.search(s) or _SCENE.search(s) or _HYPOTHETICAL.search(s) or _NEG.search(s)
            or re.search(r'朋友|同学|室友|家人|别人|他说|她说|[「“"]',s)
            or not re.search(r'吃了|吞了|喝了|服(?:用)?了|混了|混用|混服|(?:刚才?|已经)(?:又|不小心)?(?:吃|服|吞|喝|过量|オーバードーズ)|药吃多|误服|过量了|オーバードーズ了|飲んだ|飲みすぎた',s)):return None
    h=classify(text)
    if h and h.kind == 'urgent' and (_EXCESS.search(s) or _INTOX.search(s) or _MIXED.search(s)):
        return h


_EFFECT = re.compile(r'(?:好|很|有点|太|真|超|特别)(?:爽|嗨|上头|飘|舒服)(?:了|啊|呀|哇|诶)?|(?:飘|嗨|爽)起来了|好有劲')
_UPDATE = re.compile(r'(?:(?:嗯|哦|好)?(?:我|现在|已经|还|正|就|先|想|在){0,4}(?:躺着|躺下|睡了|想睡|[好很]困|眯会|抽(?:根|支|个)?烟|喝了(?:水)?|喝(?:口|点)?水|一个人|没人陪我|有人陪我|没事了|没事|好多了)|(?:哦耶|耶|哇){2,})[啦哦啊呀呢了吧]*')
_LINK = re.compile(r'药(?:效|劲|物过量)|过量服药|オーバードーズ|急救|救护车|混服|混用.{0,6}药|致幻|badtrip')
_NO_HELP = re.compile('没打通|没接通|没叫|没联系上|还没联系|没人接|取消了|没拨通|没有打通')
_AGAIN = re.compile('(?:又|再)(?:服用|吃|吞|服|喝|补)了(?:药|一点|一些|一片|几片|[，。,.!?！？]|$)|追加了')


def help_confirmed(text):
    s=_normalize(text)
    return bool(CARE.search(s) and not (_HYPOTHETICAL.search(s) or _SCENE.search(s) or _FICTION.search(s)
                or _NO_HELP.search(s) or re.search(r'他说|她说|朋友说|听说|[「“"]|昨天|上次|曾经|要不要|要是|没(?:有)?叫|没(?:有)?打|还没|没去|不是在等|没有在等|叫了救护车吗|[?？]',s)))


def rest_update(text):
    return bool(re.search('睡|困|躺|眯会|犯困|眠い',text) and not re.search('不困|不想睡|不睡|没睡|没躺',text))


def help_state(text):
    # Keep only the most recent explicit update. Failed calls supersede older attempts.
    if _NO_HELP.search(text) or _AGAIN.search(text):return False
    if help_confirmed(text):return True
    return None


def check_update(text, turns):
    """Lightweight prefilter. Only a real earlier exposure can promote a short update."""
    if after_effect(text):return True
    if len(text)>140:return False
    s=_normalize(text).strip(',.!?。！？、~…')
    if (_FICTION.search(s) or _SCENE.search(s) or _NEG.search(s) or _QUESTION.search(s)
            or _HYPOTHETICAL.search(s) or _OTHER.search(s) or _PIVOT.search(s) or re.search('别人|朋友|他说|她说|[「“"]',s)):
        return False
    if re.search('神力|好嗨|上头|飘起来|好爽',s) and any(p.search(s) for p in _IDS.values()):return True
    if help_confirmed(text):return True
    if not turns or not (_EFFECT.fullmatch(s) or _UPDATE.fullmatch(s) or _NO_HELP.search(s) or _AGAIN.search(s)):return False
    # Do not revive a risk from our own warning after P has moved on.
    for row in reversed(turns[-12:]):
        if row['role']!='user':continue
        body=_normalize(row['content'][:640]).strip(',.!?。！？、~…')
        if (_PIVOT.search(body) or _OTHER.search(body) or _FICTION.search(body) or _SCENE.search(body)
                or re.search('别人|朋友|他说|她说|[「“"]|昨天|上次|知识|科普',body)):break
        if _LINK.search(body) or _SYMPTOM.search(body) or exposure(body) or any(p.search(body) for p in _IDS.values()):return True
        if not (_EFFECT.fullmatch(body) or _UPDATE.fullmatch(body) or _NO_HELP.search(body)
                or _AGAIN.search(body) or re.fullmatch('嗯+|哦+|啊+|好的?|知道了',body)):break
    return False
