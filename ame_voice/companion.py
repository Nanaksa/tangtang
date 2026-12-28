"""Call-local quiet company. No screen input or unsolicited recurring prompts."""
import re
import unicodedata

NAME=re.compile(r'^\s*(?:(?:喂|嘿|ね[えぇー])[、，。！!？?,\s]*)?(?:糖糖|[あア][めメ](?:ちゃん|チャン))[、，。！!？?,\s]*')
ENTER=re.compile(
    r'(?:请|你|可以|能不能|先|就|现在)*(?:陪我(?:打游戏|玩游戏|挂着电话|挂着|连麦|打会儿?游戏|挂着聊会儿?)|'
    r'(?:电话|通话)(?:就|先)?(?:这样|这么)?挂着(?:陪我|就好|就行|别挂断)|'
    r'(?:开启|打开|进入|切换到)?(?:游戏)?陪伴模式|(?:我在|我要|我想)打游戏你?陪我(?:挂着(?:电话)?)?)'
    r'(?:吧|好吗|好不好|可以吗|就好|就行|吗)?|'
    r'(?:今から|これから)?(?:ゲーム(?:する|してる|やる|中だ)から)?(?:通話|電話)(?:を|は)?'
    r'(?:(?:繋|つな)い(?:でおいて|どいて)|(?:(?:繋|つな)いだ|した)まま(?:でいい|にして|でいて|にしよ[うっ]?))(?:よ|ね|かな|ですか)?')
LEAVE=re.compile(
    r'(?:(?:关闭|退出|结束|取消)(?:游戏)?陪伴模式|(?:继续|恢复|开始)?正常聊(?:天)?|'
    r'(?:你)?可以说话了|我们继续聊(?:天)?)(?:吧|了|啊)?|'
    r'(?:もう|また)?(?:(?:普通に|いつも通り)話そ[うっ]?|話していいよ|話してもいいよ|通話モードを戻して)')
QUIET=re.compile(r'(?:先|你先|请)?(?:安静一点|安静点|别说话|别出声|不要说话|别打扰我|不用说话|别主动说话)(?:吧|了)?|'
                 r'(?:ちょっと|しばらく|今は)?(?:静かにして|黙ってて|話しかけないで|静かにしてて)(?:ね|よ)?')
OCCASIONAL=re.compile(r'(?:你可以|可以|你)?偶尔(?:主动)?(?:跟我|和我)?(?:说说话|说两句|聊两句|搭句话)(?:吧|就好|就行)?$|'
                      r'たまに(?:は)?(?:話しかけて|声かけて)(?:ね|よ|いいよ)?$')
IDLE_SECONDS=240
NOTE='P、あたしもまだいるよ。'
DIRECT=re.compile(
    r'你(?:觉得|怎么看|喜欢|想吃|在做什么|在干嘛|能不能陪|陪我聊|说两句|给我讲|讲个故事|在吗)|'
    r'在吗$|跟我说说话|陪我聊聊|(?:ねえ|ねぇ)(?:聞いて|どう思う|話して|今何してる|何してる)|'
    r'どう思う(?:の)?$|今何してる(?:の)?$|何か話して|話しかけて|(?:今|まだ)?(?:聞いてる|そこにいる)(?:の)?$')
ACK={'enter':'うん、繋いどく。呼んでね。','leave':'うん、また話そ。','wake':'うん、聞いてる。',
     'occasional':'じゃ、たまに声かけるね。'}

# Whole spoken requests only. Neither "good night" nor a name in a dream
# can open the dialogue path. These two confirmations are local recordings.
SLEEP_ACK='おやすみ、ピー。ここにいるよ。'
WAKE_ACK='うん、起きた？'
_SLEEP=re.compile(
    r'(?:请|你|可以|能不能|现在|就|先|今晚|今天|我想|我想让你|我要睡了|我要睡觉了|我困了){0,3}'
    r'(?:陪我睡(?:觉|着|一会儿?)?|陪我到睡着|陪我直到我睡着|陪着我睡(?:觉|着)?|'
    r'(?:打开|进入|开启|切换到|开始)陪睡模式|(?:挂着电话|打着电话|连麦)陪我睡觉?)'
    r'(?:吧|啦|好吗|好不好|可以吗|行吗|就好|吗)?|'
    r'(?:今夜は?|今日は?|もう)?(?:(?:寝る|眠る|寝付く|寝つく|眠りにつく)まで(?:そば|側)にいて(?:くれる|ほしい|欲しい)?|'
    r'(?:寝落ち通話|添い寝)(?:しよ[うっー]?|して|モード(?:にして)?)|(?:電話|通話)(?:を)?(?:つな|繋)いだまま寝よ[うっー]?)(?:ね|よ)?')
_END=re.compile(r'(?:请|现在)?(?:退出|关闭|结束|取消)陪睡模式(?:吧|了)?|(?:添い寝|寝落ち通話)モード(?:を)?(?:解除|終了|終わり|やめて|オフ)(?:して)?')
_WOKEN=re.compile(r'我(?:已经)?(?:睡)?醒了(?:啊|呀|啦)?|早(?:安|上好)|おはよ[うー]?|(?:もう)?起きたよ|(?:我们)?继续聊天吧?|また話そう|'
                  r'醒醒(?:吧|啦)?|该起床了|可以说话了|起きて(?:ね|よ)?|もう話していいよ')
# A whole sleep request can explicitly suppress the single good-night clip.
# "别说话" alone is still handled by the ordinary call controls.
_SILENT=re.compile(r'(?:请|你|先|就){0,2}(?:不用回复(?:我)?|别说晚安|不用说晚安|不要出声|不用出声|别出声|别说话|不要说话|不用说话|安静就好)(?:了|哦|吧)?|'
                   r'(?:返事(?:は)?(?:いらない|しないで)|何も言わないで|静かにしてて)(?:ね|よ)?')
_ASR_ALIAS=r'唐唐|堂堂|雨ちゃん'
_SLEEP_NAME=re.compile(rf'^(?:(?:喂|嘿|ね[えぇー]))?(?:糖糖|{_ASR_ALIAS}|[あア][めメ]?(?:ちゃん|チャン))')
CONTROL_ALIAS=re.compile(rf'^(?:(?:喂|嘿|ね[えぇー]))?(?:{_ASR_ALIAS})')
# Name-only wake is opt-in per sleep, never inferred from hearing a name in
# an ordinary call. ASR homophones still need the full original wake command.
_NAME_WAKE=re.compile(r'(?:我)?叫你(?:的)?名字(?:你)?就(?:醒|起来|回应|回我|答我)|'
                      r'(?:名前|なまえ)(?:を)?(?:呼|よ)んだら(?:起きて|返事して)(?:ね)?')

def sleep_suffix(text):
    return bool(_WOKEN.fullmatch(compact(text)))

def sleep_silence(text):
    """A VAD split after the sleep command can separate its quiet suffix."""
    return bool(_SILENT.fullmatch(NAME.sub('',compact(text),count=1)))

def sleep_command(text):
    # Homophones only count before a complete sleep command. Keep ordinary
    # names and companion-mode background filtering unchanged.
    line=compact(text)
    name=NAME.match(line) or CONTROL_ALIAS.match(line)
    if name:line=line[name.end():]
    if _SLEEP.fullmatch(line):return 'strict'
    spoken=_SLEEP.match(line)
    quiet=_SILENT.match(line)
    if ((spoken and _SILENT.fullmatch(line[spoken.end():])) or
            (quiet and _SLEEP.fullmatch(line[quiet.end():])) or
            re.fullmatch(r'(?:请|今晚)?安安静静地?陪我睡觉?吧?|(?:请|今晚)?安静地?陪我睡觉?吧?',line)):
        return 'silent'
    wake=_NAME_WAKE.search(line)
    if wake and wake.end()==len(line) and _SLEEP.fullmatch(line[:wake.start()]):return 'name'
    return ''

def sleep_start(text):
    return bool(sleep_command(text))

def sleep_end(text,*,name_wake=False):
    line=compact(text)
    if name_wake and line in ('糖糖','あめちゃん','アメちゃん','アメチャン'):return True
    name=_SLEEP_NAME.match(line)
    if name:line=line[name.end():]
    return bool(_END.fullmatch(line) or (name and _WOKEN.fullmatch(line)))


def compact(text):
    return re.sub(r'[\W_]+','',unicodedata.normalize('NFKC',text or ''))


class Gate:
    """Only the serial decoder changes the mode, even across overlapping turns."""
    def __init__(self):
        self.active=False
        self.once=False

    def route(self,text,control):
        """None drops ambient speech before it can interrupt or reach dialogue."""
        short=compact(text)
        name=NAME.match(short)
        line=short[name.end():] if name else short
        invite=OCCASIONAL.search(line)
        if invite and ((not invite.start() and self.active) or ENTER.fullmatch(line[:invite.start()])):
            self.active=self.once=True
            return 'occasional'
        enter=ENTER.match(line)
        if enter and QUIET.fullmatch(line[enter.end():]):
            self.active=True
            self.once=False
            return 'quiet'
        if ENTER.fullmatch(line):
            self.active=True
            self.once=False
            return 'enter'
        # A direct call by name isn't a new topic. Keep the prior sentence
        # available for translation and resumption in either mode.
        if name and not line:return 'wake'
        if not self.active:return ''
        if LEAVE.fullmatch(line):
            self.active=self.once=False
            return 'leave'
        if QUIET.fullmatch(line):
            self.once=False
            return 'quiet'
        if name or DIRECT.match(line) or control(short):return ''
        return None
