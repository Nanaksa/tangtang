"""Single-job call control. Never sends text messages to QQ."""
from pathlib import Path
import threading,os,subprocess,json,queue,time,re
import unicodedata
import numpy as np
import psutil
import soundfile as sf
from sounddevice import PortAudioError
from hearing import Recognizer,Capture,still_valid,GpuPressure
from audio_io import Players,outputs
from voice_engine import VoiceEngine,HOME,VOICES,phrases,language,ZH_DEFAULT,chosen_sample,read_clip,reference_path
import prosody
from prosody import spoken_name
import lesson
import companion

RELAY=Path(os.environ.get('AME_RELAY',Path(__file__).resolve().parents[1]/'relay'))
PYTHON=RELAY/'.venv/Scripts/python.exe'
PREFERRED={'chinese':ZH_DEFAULT,'japanese':'idle'}
JA_HELLO='ねえ、P。聞こえる？ 今、何してたの？'
JA_CALL_NAME='ねえ、P。'
CALL_NAME_REQUEST=re.compile(r'(?:糖糖|你|请)?(?:叫我一声p?|叫一下我的名字|叫我的名字|叫我p)(?:吧|好吗)?|'
                             r'(?:ね[えぇー])?(?:(?:私の|僕の|俺の)?名前(?:を)?|(?:p|ピー|ぴー)(?:って|と))呼んで(?:みて|よ|くれる)?')

# Recognize old commands for a local Japanese acknowledgement, never a mode change.
LANGUAGE_COMMAND=re.compile(
    r'(?:糖糖|那|请|麻烦你|你|现在|还是|我想听|接下来|可以|能不能|能|给我|换成|换|切换到|改成|改用|说|讲|用|用回|咱们|我们|じゃあ|やっぱり)*'
    r'(?:(?P<chinese>中文|普通话|中国[語语]|ちゅうごくご)|(?P<japanese>日语|日文|日本[語语]|にほんご))'
    r'(?:(?:で|を)?(?:話|话|はな)しましょ[うー]?[かねよ]?|'
    r'(?:跟我|和我|说|说话|聊|聊天|回答|回复|可以吗|好不好|好吗|吧|啊|吗|呢|で話して|にして|でお願い|でいいよ|で話そう|で答えて)*)'
)

def language_request(text):
    short=re.sub(r'[\W_]+','',unicodedata.normalize('NFKC',text))
    match=LANGUAGE_COMMAND.fullmatch(short)
    return match.lastgroup if match else None

# Match a request about the last line, not a story about someone else.
_SAID=r'(?:你(?:刚才|刚刚|刚)?|(?:刚才|刚刚)你?)(?:说的|讲的)'
_LINE=rf'(?:(?:{_SAID}|你(?:刚才|刚刚)?|(?:刚才|刚刚)你?)?(?:那句|这句|上一句|最后一句|那段|这段)(?:话|日语)?|{_SAID}(?:话|日语)?|你(?:刚才|刚刚|刚)?在?(?:说|讲)(?:什么|啥))'
_EXPLAIN=r'你?(?:能不能|能|可以|请)?(?:帮我|给我)?(?:翻译(?:成中文|为中文)?(?:一下|下)?|(?:用)?中文(?:再)?说(?:一遍|一下)|说中文)'
_MISSED=(r'我?(?:刚才|刚刚)?(?:有点|还是|还真|还|都|完全|真的|实在)?'
         r'(?:听[得的地]?不(?:太|大)?(?:懂|明白)|没(?:有)?(?:能|太|怎么)?听(?:太)?(?:懂|明白))')
TRANSLATE_JA=re.compile(
    rf'(?:糖糖|那个|等等|等一下|等下|先停一下|停一下|嗯|啊|诶){{0,3}}'
    rf'(?:(?:你)?(?:说|讲)[得的]?太快了?)?(?:{_LINE})?'
    rf'(?:{_MISSED}(?:了|啊|呀|(?:你的)?日语|{_LINE})?){{1,5}}(?:{_EXPLAIN})?'
    r'(?:啊|呀|吧|吗|呢)?')

_MEANING=re.compile(r'(?:是?(?:什[么麼]|啥)意思|怎么翻译|(?:用)?中文怎么说)[呀啊呢吗嗎]*')
_FRAME=re.compile(rf'^(?:糖糖|那个|等等|嗯|啊|诶)?(?:{_MISSED})?(?:{_SAID}|刚才那个词?)?')
_TERM=re.compile('[ぁ-ゖァ-ヺー一-鿿々]{1,64}')
_KANA=re.compile('[ぁ-ゖァ-ヺ]')
_AUDIBLE_LINE=object()

def _term(prefix):
    term=_FRAME.sub('',prefix,count=1)
    term=re.sub(r'(?:这|那)(?:个词|句话?|个单词)$','',term)
    if not (_TERM.fullmatch(term) and _KANA.search(term)):return None
    if re.search('[你这這听聽]|[他她我][说說问問]|翻[译譯]|不用|不要|我想|[说說]的',term):return None
    return term

def translation_intent(text):
    """Return None for chat, '' for a retry, _AUDIBLE_LINE or a specific term."""
    line=unicodedata.normalize('NFKC',text or '')
    if len(line)>200 or re.search(r'https?://|\[CQ:|[<>]',line,re.I):return None
    compact=re.sub(r'[\W_]+','',line)
    name=companion.NAME.match(compact)
    if name and not _MEANING.fullmatch(compact[name.end():]):
        compact=compact[name.end():]
    short=compact.translate(str.maketrans('聽沒譯語這說麼','听没译语这说么'))
    # Strip a misheard name only for a complete "I didn't understand" command.
    # Preserve the original spelling for word lookups and ordinary dialogue.
    missed=short if name else companion.CONTROL_ALIAS.sub('',short,count=1)
    if TRANSLATE_JA.fullmatch(missed):
        if missed.endswith('吗') and '我' not in missed and not re.search(_EXPLAIN+'吗$',missed):return None
        return _AUDIBLE_LINE if re.search(_LINE,missed) else ''
    # A single VAD segment can contain both the term question and a repeat.
    m=_MEANING.search(compact)
    if not m or (compact[m.end():] and not TRANSLATE_JA.fullmatch(short[m.end():])):return None
    prefix=compact[:m.start()]
    term=_term(prefix)
    if term:return term
    # A code-switched question can arrive as repeated Latin syllables + 是什么意思.
    # Only use this as a request for the audible line, never translate the noise.
    if re.fullmatch('[a-zA-Z]{5,64}',prefix):
        words=re.findall('[a-z]+',line.lower())
        if len(words)>=4 and any(words[i:i+2]==words[-2:] for i in range(len(words)-3)):
            return _AUDIBLE_LINE
    return None

def translation_request(text):
    return translation_intent(text) is not None

def pending_translation(text,source,audible):
    """A repeat before the first audio packet still targets the in-flight answer."""
    if not source:return False
    term=translation_intent(text)
    if term is _AUDIBLE_LINE:return source==audible
    return term=='' or term==source

class TranslationContext:
    """Keep lookup context local to a call and independent from the character's memory."""
    def __init__(self):
        self.retry=self.fragment=None
        self.completed=self.audio=None
    def resolve(self,text,recognized,last_ja,*,allow_fragment=True):
        short=re.sub(r'[\W_]+','',unicodedata.normalize('NFKC',text))
        term=translation_intent(text)
        fragment,self.fragment=self.fragment,None
        joined=term is None and fragment and recognized<=fragment[1] and _MEANING.fullmatch(short)
        if joined:
            term=fragment[0]
        if term is None:
            self.retry=self.completed=self.audio=None
            if allow_fragment and len(text)<=100 and not re.search(r'https?://|\[CQ:|[<>]',text,re.I):
                piece=_term(short)
                if piece:self.fragment=(piece,recognized+3)
            return None,None
        if term is _AUDIBLE_LINE:
            # A new question with an undecodable term is not a retry of a previous lookup.
            term=last_ja
            kind='回到上一句'
        elif term:
            # A weak initial vowel or dropped nasal is only repaired with direct
            # evidence from the last audible line, never as a global replacement.
            if re.fullmatch('[きけ決决]まん?ない?',term) and '決まんない' in (last_ja or ''):
                term='決まんない'
            kind='分段词句' if joined else '指定词句'
        elif self.retry and recognized<=self.retry[1]:
            term=self.retry[0]
            kind='重复请求'
        else:
            term=last_ja
            kind='上一句'
        if not (term and self.retry and recognized<=self.retry[1] and self.retry[0]==term):
            self.completed=self.audio=None
        self.retry=(term,recognized+18) if term else None
        return kind,term

JA_ONLY='日本語で話すね。わからなかったら教えて。'
FIXED_TRANSLATIONS={
    companion.SLEEP_ACK:'晚安，P。我就在这儿。',
    companion.WAKE_ACK:'嗯，醒啦？',
    companion.ACK['enter']:'嗯，电话就这么挂着。有事叫我。',
    companion.ACK['leave']:'嗯，接着聊吧。',
    companion.ACK['occasional']:'那我偶尔跟你说两句。',
    companion.NOTE:'P，我也还在呢。',
    JA_HELLO:'喂，P，听得见吗？你刚刚在干嘛呀？',
    JA_CALL_NAME:'喂，P。',
    JA_ONLY:'我用日语说，听不懂就告诉我。',
    'うん、日本語で話すね。':'嗯，那我用日语跟你说。',
    'うん、聞こえてるよ。':'嗯，听得见。',
    'うん、聞いてる。':'嗯，我在听。',
    'うん、なに？':'嗯，怎么啦？','どうしたの？':'怎么了？',
    'うん、話して。':'嗯，你说。','いるよ。どうしたの？':'在呀，怎么了？',
    **dict.fromkeys(('決まんない','決まらない','きまんない','きまらない','决まんない','决まらない'),'还没定下来。'),
}

PREBUFFER=.24
PAUSE=re.compile(r'等一下|等下|等等|等会儿?|先别说了|先停一下|停一下|暂停|先停停|停|让我想一想|我想一下|ストップ|ちょっと待って|ちょっと待ってね|ちょっと考えさせて|'
                 r'(?:你|请)?(?:等我一下|先等等|先别接话|别抢话|别打断我|等我讲完|让我讲完|先听我讲完|等一下再说)(?:啊|吧|好吗)?|'
                 r'(?:まだ話の途中|少し待って|ちょっと待ってて|話を遮らないで)(?:ね|よ)?|'
                 r'(?:等一下|等下|等等|先别说话|你先别说话|先|你先|请)?(?:我还没说完|我没说完|让我说完|等我说完|听我说完)(?:啊|呢|吧)?|'
                 r'(?:ちょっと待って)?(?:まだ話してる|最後まで聞いて|話し終わるまで待って)(?:ね|よ)?')
_UNFINISHED=re.compile(r'没说完|让我说完|听我说完|等我说完|讲完|别打断我|别抢话|まだ話|最後まで聞いて|話し終わるまで待って')
HESITATION=re.compile(r'(?:其实|就是|我的意思是|我想说|我想问|我觉得|怎么说呢|那个|然后就是|'
                      r'え[ーっ]*と|その[ーぉ]|あのさ|あのねえ|なんていうか|どう言えばいいかな)$')
RESUME=re.compile(r'(?:好[了的]?|嗯|那|你|可以|请)*(?:继续|接着[说讲]|刚刚说到哪了|刚才说到哪了|然后呢|后来呢|再说一遍|'
                  r'(?:接着|继续)(?:刚才|刚刚)(?:的(?:话题)?|那句|的话|说的|没说完的)(?:说|讲)?|从刚才那里接着说)(?:吧|讲|说|说吧|说下去|啊|呢)?|'
                  r'(?:じゃあ|うん)?(?:続き|続けて|続きを話して|続きは|続きお願い|それで|さっきの(?:話の)?続き(?:を?(?:話して|聞かせて))?|'
                  r'さっきの話を続けて|もう一回言って)(?:ね|よ)?')
CHECK=re.compile(r'(?:喂|糖糖|你好|那个)?(?:你|你那边)?(?:能|可以)?听(?:见|到|得见|得到)(?:我|我的声音|我说话)?(?:吗|嘛|么|不|没有)|'
                 r'もしもし|(?:ねえ|ねぇ|もしもし)?(?:声|声が)?聞こえ(?:る|てる|ますか)|喂|喂喂|喂糖糖|听得见|听得到|听到了')
LISTEN=re.compile(r'(?:糖糖|那个|喂|诶)?(?:你听我说|听我说|我跟你说|你在听吗|你听着吗|我有件事想说)|(?:ねえ|あのね)?(?:聞いて|聞いてる|聞いてくれる|ちょっと聞いて)')
LISTEN_SHORT=('糖糖','你在吗','在吗','能听到')
CANCEL=re.compile(r'算了|不说了|换个话题|先不聊了|别说了|不用了|别提了|やっぱりいい|もういい|話を変えよう')

def timing(text):
    # Minimum space *since* recognition, never an extra pause after model latency.
    if re.search(r'救命|自杀|不想活|助けて|死にたい|别闹|やめて',text):return 0.,None
    if re.search(r'累|难过|失落|难受|哭|しんどい|つらい|悲しい',text):return .22,.85
    if re.search(r'[?？]$|吗$|么$|どうして',text):return .08,1.35
    return (.11,None) if len(text.strip('。！？!? '))<=3 else (.14,1.15)

# Only incomplete clauses receive the short continuation window. Positive
# evidence matters: proximity alone cannot turn two questions into one.
OPEN_END=re.compile(
    r'(?:けど|けれど(?:も)?|例えば|のこと|なんだけどさ|なんですが|っていうのは|っていうか|について|'
    r'聞きたいのは|言いたいのは|というのも|だったら|したら|ならば|たとえば|'
    r'我想|如果(?:说)?|因为|就是想|你觉得|今天想|关于|然后|但是|所以|的话|'
    r'我想知道|我想问你|想跟你说|想告诉你|我比较想|我在想|你能不能|要是|比如(?:说)?|'
    r'可不可以|还有就是|我的意思是|我问的是|我说的是|你刚才说的|其实就是|一方面|'
    r'我想跟你说的是|我刚才想说|我刚才想问|我有个问题想问你|你刚才提到的|'
    r'相談したいのは|さっき言ってた|ってことは|というのは)$')
_CORRECTION=re.compile(
    r'^(?:(?:我|我要|我们|那|还是|请|你)?(?:换个|换一|改成|问个|不对|不是|算了|等等|先别|别说|重说|打住|'
    r'停一下|等一下|另外一个问题|说错了)|いや|違う|やっぱり|待って|ちょっと待って|ところで|話を変え|訂正)')
_ADDENDUM=re.compile(
    r'^(?:还有就是|我指的是|我说的是|我是说|我的意思是|具体(?:点|来说)|更准确地说|或者说|比如说|'
    r'それと|それから|というか|たとえば|例えば|具体的には|正確には|つまりね|要するに)')
def wait_fragment(text,short):
    if re.search(r'[?？!！]$',text):return False
    if OPEN_END.search(short) or short.endswith(('って','から')):return True
    if len(short)>4:return False
    # ASR often drops punctuation on complete short questions.
    if re.fullmatch(r'几点(?:了|钟)?|什么时候|怎么了|咋了|为啥|干嘛|哪个|哪天|哪里|谁啊?|怎么回事|'
                    r'なに|何時|いつ|どっち|どれ|だれ|誰|どうしたの|どうなの|本当|ほんと[うー]?',short):return False
    return not re.search(r'吗$|呢$|么$|去哪$|为什么$|何してる$|どこ$|どうした$|なんで$|どうして$|元気$|大丈夫$|ですか$',short)

def continuation_window(text,short,pacing,*,lookup=False):
    """Seconds from recognition. Leave complete questions and controls alone."""
    line=text.rstrip()
    if timing(line)[0]<=0 or re.search(r'[?？!！]$',line):return 0.
    if lookup:return .26
    if HESITATION.search(short):return .76 if pacing=='gentle' else .65
    if OPEN_END.search(short) or line.endswith(('、','，',',','…','...')):
        return {'gentle':.54,'brief':.20}.get(pacing,.34)
    if not wait_fragment(line,short):return 0.
    return {'gentle':.32,'brief':.14}.get(pacing,.23)

def joinable(previous,text,gap):
    if not 0<=gap<=5.5 or len(previous)+len(text)>196:return False
    left,right=map(companion.compact,(previous,text))
    if (not left or not right or left==right or _CORRECTION.match(right)
            or _MEANING.fullmatch(right) or translation_request(text)
            or re.search(r'[?？!！]$',previous.rstrip())
            or re.search(r'^(?:他|她|别人|朋友|先生|友達)(?:说|问|が言)',right)):
        return False
    # Never let a new control, an urgent request, or a private phrase become
    # an ordinary continuation. The caller checks the combined text again.
    if companion_control(text,right) or companion_control(previous,left):return False
    return bool(HESITATION.search(left) or OPEN_END.search(left)
                or previous.rstrip().endswith(('、','，',',','…','...'))
                or _ADDENDUM.match(right))

def resume_point(pending,parts,continuing):
    """Retain the end of confirmed phrases across consecutive interruptions."""
    if not parts:return pending
    prefix=(pending[2] if continuing and len(pending)>2 else '')+''.join(parts)
    return (pending[0],time.monotonic()+120,prefix[-400:])

def resume_history(history,pending,short):
    if not (pending and time.monotonic()<pending[1] and RESUME.fullmatch(short)):
        return history
    # Model-only user context. Never claim that an interrupted draft was heard.
    retry=len(pending)>3 and pending[3]=='retry'
    note='（'+('上次连接中断，这次直接回答刚才的问题。' if retry else '接着刚才被打断的话题往下聊，别重播整段。')
    note+='上次我问的是'+json.dumps(pending[0],ensure_ascii=False)
    if len(pending)>2 and pending[2]:
        note+='。你已说完的部分是'+json.dumps(pending[2],ensure_ascii=False)+'，从这里往下说'
    note+='）'
    return [*history[:-1],dict(history[-1],content=history[-1]['content']+note)]

def played_prefix(boundaries,wire_sample):
    """A new phrase on the QQ wire proves its predecessor actually played.

    A generated or queued phrase alone proves nothing. Never pass the
    currently playing (possibly clipped) phrase as a completed statement.
    """
    if not boundaries or wire_sample<0:return ''
    return ''.join(line for (_,line),(start,_) in zip(boundaries,boundaries[1:])
                   if start<=wire_sample)

def delivered_parts(boundaries,ends,wire_sample):
    """Return completed Japanese phrases only. A started packet is not a phrase.

    The final non-silent sample proves completion even during a long gap while
    synthesizing the next phrase. Otherwise use the next start as proof. If
    neither is known, never guess an interrupted word by duration.
    """
    if not boundaries or wire_sample<0:return []
    complete=[]
    for i,(_,line) in enumerate(boundaries):
        if ((i<len(ends) and ends[i]<=wire_sample) or
                (i+1<len(boundaries) and boundaries[i+1][0]<=wire_sample)):
            complete.append(line)
        else:break
    return complete

CONNECTION_NOTICE='ごめん、こっちの通信が不安定みたい。'
QUICK={'うん、聞こえてるよ。':'check-ja','うん、聞いてる。':'listen-ja',CONNECTION_NOTICE:'connection-ja',
       companion.SLEEP_ACK:'sleep-ja',companion.WAKE_ACK:'awake-ja',
       '听得很清楚。你说吧。':'check-zh','嗯，我在听。':'listen-zh','嗯，让我想想。':'wait-zh'}

def quick(text,options,devices,interrupt):
    if text not in QUICK or options['voice']!='best':return False
    path=HOME/'voice'/'quick'/(QUICK[text]+'.wav')
    try:x=read_clip(path)
    except (OSError,RuntimeError,ValueError):return False
    if not 9000<=len(x)<96000:return False
    if not interrupt.is_set():
        with Players(devices,interrupt,options['gain'],0) as out:out.write(x)
    return True


BACKCHANNEL=re.compile(r'(?:嗯+|唔+|哦+|啊+|呃+|(?:うん+){1,4}|ああ+|ええ+|はい|そうそう|对对对?)')
# Additional very short listener sounds while the other end is talking.
# A correction, question or pause request always passes through.
NOD=re.compile(r'(?:[嗯唔哦]{1,4}对{1,2}|[嗯唔哦]{2,4}|嗯哼|对对没错|'
               r'嗯嗯我听着呢|嗯我在听呢|我听着呢|嗯嗯是的|哦原来如此|'
               r'うん[ーっ]?うん[ーっ]?|うんそうそう|うんうんそうだね|うんなるほど|うん聞いてるよ|'
               r'へ[えぇー]{1,3}|あ[ーあ]{1,3}|は[いー]い|そっか|そうだね|なるほどね?)')

def companion_control(text,short):
    from ame_state import urgent
    from memory import private_turn
    return (urgent(text) or private_turn(text) or translation_request(text) or lesson.request(text)
            or language_request(text) or CALL_NAME_REQUEST.fullmatch(short.lower())
            or (short not in ('听到了','听得见','听得到') and CHECK.fullmatch(short))
            or any(p.fullmatch(short) for p in (LISTEN,RESUME,PAUSE,CANCEL)))

# Pings only count as pings while an earlier request is unanswered.
# Corrections, new questions and requests for translation are not prefixes.
_PING=re.compile(
    r'(?:喂喂?|诶|哎|你好|ね[えぇー]|もしもし)?(?:糖糖|[あア][めメ](?:ちゃん|チャン))?'
    r'(?:(?:你|你那边)?(?:还在吗|在吗|还在听吗|在听吗|怎么没声音了|怎么不说话了|怎么还没回答|'
    r'(?:能|可以)?听(?:见|到|得见|得到)(?:我|我的声音|我说话)?(?:吗|嘛|么|不|没有))|'
    r'(?:まだ|ちゃんと)?(?:聞いてる|きいてる|聞こえる|きこえる|聞こえてる|そこにいる)(?:の|か|かな)?|'
    r'喂喂?|もしもし)')
_BUSY_FILLER=re.compile(
    r'(?i:yeah|uhh?|mhm|uhhuh|mm+|hmm+)|えーと|あーね|そうだよね|好的好的|嗯好的|我在听|'
    r'(?:嗯+|哦+|好|对){1,3}我在听|嗯嗯好|嗯对对|哦哦好|嗯好|噢+|呃嗯|好好好|'
    r'うーん|へえ+|ああそう|うんうんそう|うんそうだね|そうなんだ|はいはい|ほうほう')
# These have a conversational meaning while idle or once an answer is audible.
# Only a *whole* check or listening noise may keep a pending request alive.
_WAIT_PING=re.compile(
    r'(?:(?:喂|诶|哎|ね[ぇえー]){1,3})?(?:糖糖|[あア][めメ](?:ちゃん|チャン))?'
    r'(?:(?:你|你那边)?(?:在不在|有在听吗|还在不在|还有声音吗|能听清(?:我说话|我)?吗|'
    r'听得到吗|怎么(?:又|还)?(?:不说话|没声音|不回答|没回答|没回我)(?:了|啊|呀|呢)?)|'
    r'(?:还|有)?在听(?:我说话)?(?:吗|嘛)|まだいる(?:の|かな)?|'
    r'(?:ちゃんと|まだ)?(?:聞こえ|きこえ)(?:てますか|ていますか|ますか)|'
    r'返事まだ(?:かな)?|喂{1,3}|もしもし(?:もしもし)?|ね[えぇー]ね[えぇー])')
_WAIT_NOD=re.compile(
    r'(?:好|哦|噢|嗯|对|好的|对的|没错|嗯哼|啊|是的){1,4}|我听着呢|我在听呢|'
    r'うん(?:そう|そうだよ|そっか|なるほど)|はいそうです|そうそうそう|えっと|え[ーえ]+っと|'
    r'あの[ーぉ]+|うー+ん|(?i:okay|ok|uhhuh)')
# Strip explicit vocatives only at a prosodic boundary. Do not do fuzzy text
# matching: a single character can change a number, a name, or a negation.
_REPEAT_PREFIX=re.compile(
    r'^(?:(?:喂+|呃+|嗯+|那个|糖糖|我问你|我再问一遍|[あア][めメ](?:ちゃん|チャン)|'
    r'ね[えぇー]+|え[ーっ]*と|あのね|あのさ)[、,。 ]+){1,3}')

def _repeat_key(text):
    value=unicodedata.normalize('NFKC',text).strip().casefold()
    value=re.sub(r'[\s。！？!?…]+$','',value)
    value=_REPEAT_PREFIX.sub('',value)
    # ASR sometimes spaces individual CJK characters. Preserve numbers,
    # signs, names, quotes, negations and all internal punctuation.
    return re.sub(r'(?<=[一-龥ぁ-ヿ])\s+(?=[一-龥ぁ-ヿ])','',value)

def waiting_repeat(text,short,previous,age):
    if not 0<=age<=15.0 or not previous:return False
    if _PING.fullmatch(short) or CHECK.fullmatch(short) or _WAIT_PING.fullmatch(short):return True
    # Common tandem checks ("喂？在吗？") are ASR-segmented in either order.
    parts=re.split(r'[\s，。！？!?、,]+',text.strip(' ，。！？!?、,'))
    if 1<len(parts)<=3 and all(_PING.fullmatch(t) or CHECK.fullmatch(t) or _WAIT_PING.fullmatch(t)
                               for t in parts):return True
    if len(short)<2 or companion_control(text,short):return False
    left,right=_repeat_key(previous),_repeat_key(text)
    if not left or not right:return False
    if left==right:return True
    # A single breath may contain the same question twice. Keep the original
    # timer only when every clause repeats the full previous request verbatim.
    if len(left)<4 or len(text)>200:return False
    clauses=re.split(r'[。！？!?、,，]+',text.strip(' ，。！？!?、,'))
    return 1<len(clauses)<=3 and all(_repeat_key(t)==left for t in clauses)

class PlaybackSignal(threading.Event):
    """Tentative speech pauses the sinks, confirmed corrections cancel the turn."""
    def __init__(self):
        super().__init__()
        self.hold=threading.Event()
        self.audible=threading.Event()
        self._wire_sample=-1
        self.wire_underruns=self.wire_hold_ms=self.wire_wait_ms=0
        self.wire_interval_ms=self.wire_gap_ms=self.wire_edge_fixes=self.wire_limited=0
        self.asr_uncertain=False
        self.translation=None
        self.translation_audio=None
        self.lead_queue=None
        self.prepared=None
        self.wire_at=None
        self.first_wire_at=None
        self.request_at=self.answer_at=self.packet_at=None
        self.preview='none'
        self.voice_end_at=None
        self.asr_ms=self.tts_ms=None
        self.stages={}
        self.finish_reason=''
        self.online=''
        self.outcome=''
    @property
    def wire_sample(self):return self._wire_sample
    @wire_sample.setter
    def wire_sample(self,sample):
        # The required QQ sink updates this after writing a packet that
        # contains speech. A local speaker does not advance this clock.
        self.wire_at=time.monotonic()
        if self.first_wire_at is None:self.first_wire_at=self.wire_at
        self._wire_sample=sample

    def report(self,*,ending=False):
        """Local machine only. Exclude the separate cue sink and fallback clip."""
        try:
            import turn_metrics
            outcome=self.outcome or ('interrupted' if self.is_set() and not ending else 'cancelled')
            data=dict(outcome=outcome,interrupted=(outcome=='interrupted'))
            if self.asr_ms is not None:data['asr_ms']=self.asr_ms
            if self.stages:data['stages']=self.stages
            if outcome in ('complete','interrupted') and self.finish_reason not in ('unavailable','content_filter'):
                if self.tts_ms is not None:data['tts_ms']=self.tts_ms
                if self.first_wire_at is not None and self.voice_end_at is not None:
                    data['first_audio_ms']=max(0,round((self.first_wire_at-self.voice_end_at)*1000))
            if getattr(self,'run_ms',None):
                data.update(run_ms=self.run_ms,vad_ms=self.vad_ms,queue_ms=self.queue_ms,
                            served_model=getattr(self,'served_model',None),gpu_busy=getattr(self,'gpu_busy',None),
                            underruns=self.wire_underruns,wire_gap_ms=self.wire_gap_ms)
                timing=getattr(self,'network',None) or {}
                # A worker still using the prior counter API must keep its
                # normal completion and fault records during a rolling update.
                if outcome in ('complete','interrupted') and hasattr(turn_metrics,'edges'):
                    data.update(turn_metrics.edges(self.voice_end_at,self.request_at,self.answer_at,
                                                   self.packet_at,self.first_wire_at),preview=self.preview)
                for key in ('prepare_ms','connection_ms','visible_ms','complete_ms'):
                    if key in timing:data[key]=timing[key]
            turn_metrics.record_turn('call',**data)
        except Exception:
            # Diagnostics must never tear down a call.
            pass

def needed_space(signal,total,target,tail,head):
    from audio_io import remaining_pause
    return remaining_pause(signal,total,target,tail,head)


def safe_tone(value):
    return value if isinstance(value,str) and value in prosody.VOICE_TONES else 'neutral'

class WakePrefix:
    """One volatile, adjacent name fragment for a split wake command.

    The VAD sometimes cuts the name off at the comma. Never wake on just a
    suffix or guess the name from a partial transcript. Recheck both together
    once, locally, then erase the short copy even on cancellation or error.
    """
    def __init__(self):
        self.samples=None
        self.expires=0.
    def clear(self):
        if self.samples is not None:self.samples.fill(0)
        self.samples=None
        self.expires=0.
    def expire(self):
        if self.samples is not None and time.monotonic()>=self.expires:self.clear()
    def check(self,clip,text,arrival,asr,*,name_wake=False):
        short=isinstance(clip,np.ndarray) and clip.ndim==1 and 0<len(clip)<32000
        suffix=companion.sleep_suffix(text)
        try:
            if companion.sleep_end(text,name_wake=name_wake):return text
            if (suffix and short and self.samples is not None and arrival<self.expires
                    and time.monotonic()<self.expires):
                joined=np.concatenate((self.samples,clip))
                try:
                    confirmed,_=asr.transcribe(joined)
                    if companion.sleep_end(confirmed):return confirmed
                except (OSError,RuntimeError,ValueError):
                    # A failed optional second pass is never a wake request.
                    return ''
                finally:joined.fill(0)
        finally:self.clear()
        if short and not suffix and 0<len(companion.compact(text))<=12 and time.monotonic()<arrival+2.2:
            self.samples=clip.copy()
            self.expires=arrival+2.2
        return ''

class CallInput:
    """Separate immediate playback interruption from superseding a pending answer."""
    def __init__(self,session,listen_only):
        self.session=session
        self.listen_only=listen_only
        self.audio=queue.Queue()
        self.words=queue.Queue()
        self.lock=threading.Condition()
        self.closed=threading.Event()
        self.pending=0
        self.sounding=False
        self.queued=False
        self.waiting=False
        self.playing=False
        self.seq=0
        self.company=companion.Gate()
        self.sleeping=False
        self.wake_by_name=False
        self.hush_sleep=False
        self.timing=(None,None)
        self.run_ms=int(time.time()*1000)
        self.vad_ms=self.queue_ms=None
        self.uncertain=False
        self.doubtful=set()
        self.last_words=('',0.)
        self.pacing=prosody.Pacing()
        self.audible_ja=None
        self.lookup=None
        self.last_sound=time.monotonic()
        self.nudging=False

    def route(self,text):
        # Sleep overrides every other control, even a name, translation,
        # game invitation or an ASR fragment awaiting a second half.
        if self.sleeping:
            if not companion.sleep_end(text,name_wake=self.wake_by_name):return '',None
            self.sleeping=self.wake_by_name=self.hush_sleep=False
            return text,'awake'
        sleep=companion.sleep_command(text)
        if sleep:
            self.sleeping=True
            self.wake_by_name=sleep=='name'
            self.hush_sleep=sleep=='silent'
            self.company.once=False
            self.lookup=None
            self.pacing=prosody.Pacing()
            return text,'sleep_quiet' if sleep=='silent' else 'sleep'
        # A split "決まんない / 什么意思" should not require waking the bot.
        # Only hold a known local term or part of Ame's own audible Japanese.
        previous,self.lookup=self.lookup,None
        # Allow a vocative before an explicit control without removing it
        # from ordinary conversation or a question about the name itself.
        normalized=unicodedata.normalize('NFKC',text)
        bare=companion.NAME.sub('',normalized,count=1)
        if bare and bare!=normalized and companion_control(bare,companion.compact(bare)):
            text=bare
        if self.company.active:
            if previous and time.monotonic()<previous[1] and _MEANING.fullmatch(companion.compact(text)):
                text=previous[0]+text
        action=self.company.route(text,lambda key:companion_control(text,key))
        if self.company.once and action!='occasional' and action is not None:
            # Any new instruction supersedes the one-shot invitation.
            self.company.once=False
        if action is None and len(text)<=40:
            term=_term(companion.compact(text))
            if term and (term in FIXED_TRANSLATIONS or term in (self.audible_ja or '')):
                self.lookup=(term,time.monotonic()+3)
        return text,action

    def onset(self):
        with self.lock:
            if self.closed.is_set():return
            self.sounding=True
            self.last_sound=time.monotonic()
            if self.nudging:self.session.turn.set()
            # While quietly connected, only confirmed speech may interrupt.
            if self.company.active or self.sleeping:return
            if self.playing:
                self.session.turn.hold.set()
            elif not self.waiting:
                self.session.turn.set()

    def enqueue(self,clip):
        with self.lock:
            self.last_sound=time.monotonic()
            if self.nudging:self.session.turn.set()
            self.sounding=False
            self.pending+=1
            self.audio.put((self.last_sound,clip,getattr(self.session.capture,'last_voice_at',None)))

    def begin_note(self):
        # Reserve at most one local line per explicit invitation. Any sound,
        # even before ASR, preempts it. Never queue a synthetic user message.
        with self.lock:
            if self.sleeping or not (self.company.active and self.company.once) or self.listen_only:return False
            if (self.sounding or self.pending or self.queued or self.playing or self.waiting
                    or self.session.stop.is_set() or time.monotonic()-self.last_sound<companion.IDLE_SECONDS):
                return False
            self.company.once=False
            self.nudging=True
            self.session.turn=PlaybackSignal()
            return True

    def decode(self):
        prefix=WakePrefix()
        try:self._decode(prefix)
        finally:prefix.clear()

    def _decode(self,prefix):
        s=self.session
        asr=s.asr
        transcribe=asr.transcribe if self.listen_only else getattr(asr,'transcribe_call',asr.transcribe)
        while not self.closed.is_set() and not s.stop.is_set():
            prefix.expire()
            try:arrival,clip,voice_end=self.audio.get(timeout=.10 if self.sleeping else .05)
            except queue.Empty:continue
            if self.closed.is_set():return
            started=time.monotonic()
            # Sleep only needs the local first pass for an explicit wake
            # command. No mixed-language recovery, cue, log or pacing input.
            asleep=self.sleeping
            if not asleep:s.post('status','识别中…')
            text,_=asr.transcribe(clip) if asleep else transcribe(clip)
            if self.closed.is_set():return
            check=getattr(asr,'last_call_check','') if not (asleep or self.listen_only) else ''
            if isinstance(check,str) and check in ('kept','recovered','uncertain'):
                s.post('status',{'kept':'识别复核保留','recovered':'识别复核修正','uncertain':'识别复核存疑'}[check])
            if asleep:
                if companion.sleep_silence(text):
                    # A second, explicit "don't reply" can preempt the local
                    # good-night clip without becoming a new turn or waking us.
                    prefix.clear()
                    with self.lock:
                        self.hush_sleep=True
                        if self.playing:s.turn.set()
                    text=''
                else:text=prefix.check(clip,text,arrival,asr,name_wake=self.wake_by_name)
                if self.closed.is_set() or s.stop.is_set():return
            asr_ms=round((time.monotonic()-started)*1000)
            short=re.sub(r'[\W_]+','',text or '')
            action=''
            if short and not self.listen_only:
                text,action=self.route(text)
                short=companion.compact(text) if action is not None else ''
            if isinstance(clip,np.ndarray) and not asleep:
                s.post('status',f'收到片段 {len(clip)/16000:.2f} 秒 识别耗时 {time.monotonic()-started:.2f} 秒')
            with self.lock:
                self.pending-=1
                if self.closed.is_set() or s.stop.is_set():return
                busy=self.queued or self.waiting or self.playing
                nod=BACKCHANNEL.fullmatch(short) or NOD.fullmatch(short)
                # Real turns often exceed four seconds. Do not restart Gemini
                # for a repeated question or microphone check during that wait.
                repeat=False
                if busy and not action and not self.listen_only and not self.sleeping:
                    nod=nod or _BUSY_FILLER.fullmatch(short)
                    # Do not cancel a translation on the same command while the
                    # model or first audio is pending. A new target always wins.
                    if (short and not self.queued and (self.waiting or self.playing)
                            and not s.turn.is_set() and getattr(s.turn,'translation',None)
                            and s.turn.first_wire_at is None and 0<=arrival-self.last_words[1]<=18
                            and pending_translation(text,s.turn.translation,self.audible_ja)):
                        repeat=True
                        s.post('status','同一翻译请求合并，继续本轮译音')
                    # Synthesis can already have handed off to the output queue
                    # without putting a single sample on the wire. During this
                    # gap suppress only a verbatim repeat of a full question.
                    elif (self.playing and not self.queued and len(short)>=4
                            and s.turn.first_wire_at is None and 0<=arrival-self.last_words[1]<=15
                            and _repeat_key(text)==_repeat_key(self.last_words[0])
                            and not companion_control(text,short)):
                        repeat=True
                # An old sink can still be unwinding after a new turn was
                # queued. Its playing flag says nothing about the new answer.
                # A translation waiting in the prebuffer is also unanswered.
                before_translation=(self.playing and getattr(s.turn,'translation',None)
                                    and s.turn.first_wire_at is None and not s.turn.is_set())
                if (not repeat and short and not self.listen_only and not self.sleeping
                        and (self.queued or (self.waiting and not self.playing) or before_translation)
                        and self.last_words[0]):
                    previous,at=self.last_words
                    if action=='wake' and not self.company.active:
                        repeat=0<=arrival-at<=15.0
                    elif not action:
                        repeat=waiting_repeat(text,short,previous,arrival-at)
                        if (not repeat and _WAIT_NOD.fullmatch(short) and not re.search('[?？]',text) and 0<=arrival-at<=15.0
                                and not companion_control(previous,companion.compact(previous))):
                            nod=True
                    if repeat:s.post('status','等待中保留原问题，忽略重复或听力确认')
                if action:nod=False
                if short and not (repeat or (busy and not self.listen_only and nod and not re.search('[?？]',text))):
                    if (self.waiting or self.playing) and not s.turn.is_set():
                        stage=('已出声' if getattr(s.turn,'first_wire_at',None) is not None else
                               '播放前' if self.playing else '等待中')
                        target='翻译请求' if translation_request(text) else '控制' if action else '新片段'
                        previous_kind='译音' if getattr(s.turn,'translation',None) else '回答'
                        s.post('status',f'{previous_kind}被替换 · {stage} · {target}')
                    self.seq+=1
                    self.timing=(voice_end,asr_ms)
                    self.vad_ms=max(0,round((arrival-voice_end)*1000)) if voice_end is not None else None
                    self.queue_ms=max(0,round((started-arrival)*1000))
                    self.uncertain=check=='uncertain'
                    if self.uncertain:self.doubtful.add(self.seq)
                    self.last_words=(text,arrival)
                    self.queued=True
                    s.turn.set()
                    # Learn only from accepted dialogue. A check, repeated
                    # request, uncertain recognition or control is not a sample.
                    pacing=None
                    if (not self.listen_only and not action and not self.uncertain and not nod
                            and isinstance(clip,np.ndarray) and not companion_control(text,short)):
                        pacing=self.pacing.observe(clip,text)
                    self.words.put((self.seq,text,(action,self.company.active,pacing),time.monotonic()))
                elif self.listen_only:
                    s.gate.clear()
                elif self.playing and not self.pending and not self.sounding:
                    s.turn.hold.clear()
                    if not asleep:s.post('status','空片段或短应声，从暂停处继续朗读')
                elif self.waiting and not asleep:
                    s.post('status','空片段或短应声，保留正在生成的回答')
                del clip
                self.lock.notify_all()

    def current(self,token,play=False,check_only=False,*,translation=None):
        # Do not speak over a possible correction. A clip only supersedes the answer
        # once it has recognizable content. All ASR work is on one serial thread.
        s=self.session
        with self.lock:
            while (self.pending or (self.sounding and not self.company.active and not self.sleeping)) and token==self.seq and not s.stop.is_set():
                self.lock.wait(.05)
            if token!=self.seq or s.stop.is_set():return False
            if check_only:return not s.turn.is_set()
            if play:
                if s.turn.is_set() or (self.sleeping and self.hush_sleep):return False
                self.waiting=False
                self.playing=True
            else:
                self.queued=False
                s.turn=PlaybackSignal()
                s.turn.translation=translation
                s.turn.voice_end_at,s.turn.asr_ms=self.timing
                s.turn.run_ms,s.turn.vad_ms,s.turn.queue_ms=self.run_ms,self.vad_ms,self.queue_ms
                s.turn.asr_uncertain=self.uncertain
                self.waiting=not self.listen_only
            return True

def _call_pieces(text,lead=None):
    """Use the same phrase boundaries for preview validation and playback."""
    # The greeting and language acknowledgements are single reference
    # units. Do not split them or change what a translation refers to.
    if text in FIXED_TRANSLATIONS and len(text)<=36:return [text]
    pieces=list(prosody.call_turns(text))
    if lead and pieces and pieces[0]!=lead and pieces[0].startswith(lead):
        rest=pieces[0][len(lead):].strip()
        if (len(lead)>=7 and len(rest)>=5 and _KANA.search(rest)
                and not re.search(r'[「」『』“”"（）()]',pieces[0])):
            pieces[:1]=[lead,rest]
    return pieces

class _LeadFeed:
    """One preview and one final answer share the same wake-up queue."""
    def __init__(self,events):
        self.events=events
        self.sent=False

    def put(self,part):
        if self.sent:raise ValueError('extra preview')
        self.sent=True
        self.events.put_nowait((None,part,time.perf_counter()))

    put_nowait=put


class _LeadTiming:
    """Short-lived per-call evidence only. No audio or conversation text."""
    def __init__(self):
        self.last=None

    def delay_ms(self,line,tone,turn,*,busy,warm,ready):
        # A partial clause, a doubtful transcript or a cold path can change
        # considerably by the time the final wording is available.
        if (not ready or busy is True or turn.asr_uncertain or line in QUICK or
                not 9<=len(line)<=26 or not _KANA.search(line) or
                not line.endswith(('。','？','！','?','!')) or
                re.search(r'[「」『』（）“”"()\n…]|[。！？!?].',line)):
            return 240
        actual=prosody.expression(line,tone)
        previous=getattr(turn,'previous_tone',None)
        if self.last=='changed':return 180
        if actual not in ('neutral','soft','night','tired') or (previous and previous!=actual):
            return 150
        if not line.endswith('。') or actual!=tone:return 90
        # A missing GPU sample is not permission to assume idle. Start
        # immediately only after a validated, useful overlap on this call.
        if busy is False and warm:
            if self.last=='matched' and previous==actual:return 0
            if self.last is None:return 40
        return 60

    def observe(self,turn,draft,elapsed,route):
        self.last=None
        if (turn.is_set() or turn.asr_uncertain or route!='gemini' or
                turn.finish_reason not in ('','stop','STOP') or elapsed<0):
            return
        if draft.line and not draft.final:
            self.last='changed'
        elif turn.prepared is not None and elapsed>=.10:
            self.last='matched'
        elif turn.preview=='short' or turn.prepared is not None:
            self.last='short'


class _Draft:
    """Separate stop signal for speculative synthesis. Never cancels the call."""
    def __init__(self,turn):
        self.turn=turn
        self.preview_deadline=None
        self.line=None
        self.answer_clock=None
        self.expected_tone=None
        self.neutral_tone='neutral'
        self.final=None
    def is_set(self):
        final=self.final
        return self.turn.is_set() or (final is not None and (not final or
               (self.line is not None and not final.startswith(self.line))))
    def wait(self,timeout):
        # The voice pipe may be reconnecting. Honor both the call's cancel
        # event and a mismatched completion without touching the parent turn.
        end=time.monotonic()+timeout
        while not self.is_set():
            remain=end-time.monotonic()
            if remain<=0:return self.is_set()
            self.turn.wait(min(.012,remain))
        return True
    def finish(self,answer,worker):
        ok=(getattr(worker,'finish_reason','') in ('','stop','STOP')
            and getattr(worker,'route','') not in ('local','gemini-backup'))
        final=answer if ok and isinstance(answer,str) else ''
        line=self.line
        if line and final:
            pieces=_call_pieces(final,line)
            # A prefix alone is insufficient: a tiny suffix, quotation or
            # regrouped sentence can force resynthesis of the entire phrase.
            if not pieces or pieces[0]!=line:final=''
            elif self.expected_tone is not None:
                # If the final delivery changes, abort an unusable take now,
                # before it consumes the entire GPU budget. The actual playback
                # still checks text, tone, selected voice, seed and temperature.
                tone=safe_tone(getattr(worker,'tone',None))
                if tone=='neutral':tone=self.neutral_tone
                if prosody.expression(line,tone)!=self.expected_tone:final=''
        self.final=final

class Dialogue:
    """One agent per call. Cancel a tagged request without unloading the worker."""
    def __init__(self):
        self.p=None
        self.serial=0
        self.active_request=None
        self.tone='neutral'
        self.route=''
        self.finish_reason=''
        self.stages={}
        self.company=False
        self.pacing=None
        self.lock=threading.Lock()
    def warm(self):
        with self.lock:
            if self.p and self.p.poll() is None:return self.p
            self.p=subprocess.Popen([str(PYTHON),'-B','-X','utf8',str(HOME/'agent.py'),'--serve'],
                cwd=RELAY,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW)
            return self.p
    def interrupt(self,signal,thread):
        # The response reader drains the one terminal frame, including a
        # response racing the cancel. Never leave a stale frame in the pipe.
        with self.lock:
            current=self.active_request
            if current and current[0] is signal:
                _,p,serial=current
                try:
                    p.stdin.write((json.dumps({'cancel_turn':serial})+'\n').encode())
                    p.stdin.flush()
                except (OSError,ValueError):pass
        thread.join(.16)
        if thread.is_alive():
            self.close()
            thread.join(.08)
            return False
        return True
    def close(self,expected=None):
        with self.lock:
            p=self.p
            if p is None or (expected is not None and p is not expected):return
            self.p=None
            # The Windows venv stub may own a second interpreter. Stop exactly this
            # call's worker; killing just the launcher can leave stdout blocked.
            try:
                p.stdin.close()
            except OSError:pass
            try:p.wait(timeout=.08)
            except subprocess.TimeoutExpired:
                try:
                    for child in psutil.Process(p.pid).children():
                        try:
                            args=child.cmdline()
                            if '--serve' in args and str(HOME/'agent.py') in args:
                                child.terminate()
                                child.wait(timeout=.4)
                        except psutil.Error:pass
                except psutil.Error:pass
                if p.poll() is None:p.kill()
                try:p.wait(timeout=.65)
                except subprocess.TimeoutExpired:return
            p.stdout.close()
    def exchange(self,history,lang,interrupt,*,translate_ja=None,lesson_mode=None):
        self.stages={}
        self.route=self.finish_reason=''
        if interrupt.is_set():return ''
        p=self.warm()
        if interrupt.is_set():
            self.close(p)
            return ''
        try:
            data={'messages':history[-13:],'language':'japanese','defer_log':True}
            if self.company:data['companion']=True
            leads=getattr(interrupt,'lead_queue',None)
            if leads is not None:data['stream_lead']=True
            if getattr(interrupt,'asr_uncertain',False):data['asr_uncertain']=True
            elif getattr(interrupt,'previous_tone',None):
                data['previous_tone']=safe_tone(interrupt.previous_tone)
            if self.pacing:data['pacing']=self.pacing
            if translate_ja is not None:
                data={'language':'chinese','translate_ja':translate_ja,'defer_log':True}
                if lesson_mode:
                    data.update(language=lang,lesson_mode=lesson_mode)
            # Keep the untagged protocol for simple standalone clients.
            tagged=isinstance(interrupt,PlaybackSignal) and p is self.p
            with self.lock:
                if interrupt.is_set():return ''
                self.serial+=1
                serial=self.serial
                if tagged:
                    data['turn_id']=serial
                    self.active_request=(interrupt,p,serial)
                p.stdin.write((json.dumps(data,ensure_ascii=True)+'\n').encode())
                p.stdin.flush()
            def read_packet():
                packet=json.loads(p.stdout.readline())
                if tagged and packet.get('turn_id')!=serial:
                    raise ValueError('mismatched phone reply')
                return packet
            result=read_packet()
            if result.get('event')=='lead':
                if leads is None or translate_ja is not None:raise ValueError('unexpected preview')
                if not interrupt.is_set():
                    leads.put_nowait((result['line'],safe_tone(result.get('tone'))))
                result=read_packet()
                if 'event' in result:raise ValueError('extra preview')
            if interrupt.is_set():return ''
            unavailable=result.get('finish_reason')=='unavailable'
            if not result.get('reply') and not unavailable:
                if result.get('error') in ('TimeoutError','GeminiTimeout'):raise TimeoutError('通话等待超时')
                raise RuntimeError('没有通话回复')
            model=result.get('served_model')
            if model in ('gemini-4-hydrogen','gemini-3.8-flash'):interrupt.served_model=model
            status=result.get('timing')
            if isinstance(status,dict):
                keys=('prepare_ms','connection_ms','reused','headers_ms','visible_ms','complete_ms','input_count','thinking_count')
                interrupt.network={k:status[k] for k in keys if type(status.get(k)) is int and 0<=status[k]<=2000000}
            self.tone=safe_tone(result.get('tone'))
            self.route=result.get('route','')
            self.stages=result.get('stages',{})
            self.finish_reason=result.get('finish_reason','')
            # A valid failure packet still carries timing and retry state.
            # Keep the worker, and never play text from an unavailable turn.
            return '' if unavailable else result['reply']
        except Exception:
            self.close(p)
            raise
        finally:
            with self.lock:
                if self.active_request and self.active_request[0] is interrupt:
                    self.active_request=None

def contact(text=None,reply=None):
    import sys
    if str(RELAY) not in sys.path:sys.path.insert(0,str(RELAY))
    if text and reply:
        from memory import DiaryMemory
        import logging
        cfg=json.loads((RELAY/'config.json').read_text('utf-8-sig'))
        DiaryMemory(cfg.get('memory_dir',RELAY.parent/'memory'),logging.getLogger('phone')).record_exchange(text,reply)
    else:
        import outreach
        outreach.phone_contact(outreach.DATABASE,time.time())


def ask(messages,lang,stop):
    if stop.is_set():return ''
    if not PYTHON.exists():raise RuntimeError('未找到 QQ 机器人的 relay 运行环境')
    data=json.dumps({'language':'japanese','messages':messages[-13:],'defer_log':True},ensure_ascii=False).encode()
    with subprocess.Popen([str(PYTHON),'-X','utf8',str(HOME/'agent.py')],cwd=RELAY,
          stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
          creationflags=subprocess.CREATE_NO_WINDOW) as p:
        end=time.monotonic()+26
        try:
            while not stop.is_set():
                try:
                    raw,_=p.communicate(input=data,timeout=.15)
                    if stop.is_set():return ''
                    try:result=json.loads(raw.decode('utf-8').strip().splitlines()[-1])
                    except Exception:raise RuntimeError('无法读取机器人回复，请检查 relay 配置')
                    if not result.get('reply') or result.get('finish_reason')=='unavailable':
                        raise RuntimeError('对话服务未返回结果，请检查网络、额度或服务状态')
                    return result['reply']
                except subprocess.TimeoutExpired:
                    data=None
                    if time.monotonic()>end:raise RuntimeError('等待机器人回复超时')
            return ''
        finally:
            if p.poll() is None:p.kill()

class Session:
    def __init__(self,post):
        self.post=post
        self.engine=None
        self._warm=None
        self._warm_started=None
        self._need_voice=threading.Event()
        self._voice_dormant=False
        self.asr=None
        self.capture=None
        self._pressure=None
        self.stop=threading.Event()
        self.gate=threading.Event()
        self.turn=self.stop
        self._attention_index=0
        self._listener_used=False
        self._last_attention=''
        self.dialogue=None
        self.reply_tone='neutral'
        self._outage=False
        self._sleep_selection=None
        self._sleep_company=False
        self._sleep_by_name=False
        self._delivery_history=None
        self._lead_timing=_LeadTiming()
    def cancel(self):
        self.stop.set()
        self._need_voice.set()
        self.turn.set()
        self.gate.set()
        if self.capture:self.capture.close()
    def prewarm(self):
        """Prime the actual voice path without opening a device or touching dialogue."""
        if self.engine is not None or (self._warm and self._warm.is_alive()):return
        self._need_voice.clear()
        self._warm_started=time.monotonic()
        def prime():
            started=time.monotonic()
            engine=None
            try:
                engine=VoiceEngine()
                loaded=time.monotonic()
                engine.reference('calm')
                encoded=time.monotonic()
                # OmniVoice loads weights and encodes the prompt on first synthesis.
                if not self._need_voice.is_set():
                    engine.say('うん。',lambda _:None,'calm',lang='japanese',seed=87,temp=.74,
                               icl=True,stop=self._need_voice)
                for key in ('idle',ZH_DEFAULT):
                    if self._need_voice.is_set():break
                    engine.reference(key)
                elapsed=time.monotonic()-started
                if not self._need_voice.is_set():
                    self.post('status',f'OmniVoice 静音预热完成 总计 {elapsed:.2f} 秒')
                self.engine=engine
            except Exception as exc:
                if engine is not None:engine.close()
                self.post('status','预热未完成，按需重新加载 '+type(exc).__name__)
        self._warm=threading.Thread(target=prime,name='voice-prime',daemon=True)
        self._warm.start()
    def release_engine(self):
        # Session thread between turns, or controller after the thread stopped.
        if self._warm and self._warm.is_alive():return
        self._warm=None
        if self.engine is not None:
            self.engine.close()
            self.engine=None
    def load(self):
        if self._warm:
            # Cancelling just before a cold prime completes can leave the
            # worker busy when real audio arrives. Allow a bounded handoff.
            now=time.monotonic()
            age=now-self._warm_started if self._warm_started is not None else 0.
            until=now+(.38 if 1.8<=age<5.0 else 0.)
            while self._warm.is_alive():
                if self.turn.is_set() or self.stop.is_set():
                    self._need_voice.set()
                    return
                if time.monotonic()>=until:self._need_voice.set()
                self._warm.join(.02)
            self._warm=None
            self._warm_started=None
        if not self.engine:
            self.post('status','正在加载本机语音模型…')
            self.engine=VoiceEngine()
    def prime_during_speech(self,inbox):
        # Only the session's serial consumer manipulates the voice engine.
        # Do not touch the old turn signal: onset already cancelled that turn.
        with inbox.lock:
            if (inbox.listen_only or inbox.sleeping or inbox.company.active
                    or inbox.closed.is_set() or self.stop.is_set() or inbox.nudging
                    or inbox.pending or inbox.queued or inbox.playing or inbox.waiting
                    or not inbox.sounding):
                return
            elapsed=time.monotonic()-inbox.last_sound
        if elapsed<0:return
        if self._pressure is not None:self._pressure.refresh()
        if elapsed>=.16:self.warm_after_idle()
    def warm_after_idle(self):
        # The shared host can unload at 58 seconds. Start only when P speaks
        # or after the confirmed request, never on an idle timer.
        if self.stop.is_set() or (self._warm and self._warm.is_alive()):return
        # Leave the real answer in charge of a cold load under GPU pressure.
        if self._pressure is not None and self._pressure.busy() is True:return
        if self._voice_dormant:
            self._voice_dormant=False
            if self.engine is None or getattr(self.engine,'_last_audio',None) is None:
                self.release_engine()
                self.prewarm()
                return
        age=getattr(self.engine,'_last_audio',None)
        if type(age) in (float,int) and time.monotonic()-age>=55:
            self.release_engine()
            self.prewarm()
    def prepare_lead(self,interrupt,line,tone,deadline,draft,*,vary=True):
        # Hold all audio until final validation. The GPU worker can abandon
        # a superseded draft while keeping the confirmed answer alive.
        draft.expected_tone=prosody.expression(line,tone)
        draft.line=line
        if draft.final is not None:return
        if self._pressure is not None and self._pressure.busy() is True:
            interrupt.gpu_busy=True
            return
        if (draft.is_set() or self.stop.is_set() or line in QUICK
                or not 5<=len(line)<=36 or not _KANA.search(line)):return
        started=time.monotonic()
        if self.engine is None or deadline-started<1.3:return
        if not callable(getattr(type(self.engine),'checked_phrase',None)):return
        if self._warm and self._warm.is_alive():return
        last=getattr(self.engine,'_last_audio',None)
        if type(last) in (float,int) and started-last>=55:return
        tone=draft.expected_tone
        take=prosody.delivery(line,tone)[1][0]
        seed,temp=take.seed,take.temp
        previous=getattr(self,'_delivery_history',None)
        if vary and previous:
            from types import SimpleNamespace
            # Predict the next variation without committing an unheard take.
            shadow=SimpleNamespace(_delivery_history=previous.copy())
            seed,temp=prosody.varied_take(shadow,line,tone,take)
        chunks=[]
        interrupt.preview='stopped'
        draft.preview_deadline=min(deadline,started+4.0)
        ok=self.engine.checked_phrase(spoken_name(line),chunks.append,take.voice,'japanese',
                                      draft,seed,temp,True,self.post,tone)
        if ok and chunks and not draft.is_set() and not self.stop.is_set():
            interrupt.prepared=((line,tone,take.voice,seed,temp),chunks,
                                round(1000*(time.monotonic()-started)))
    def speech(self,text,options,devices,force_lang=None):
        interrupt=self.turn
        if interrupt.is_set():return
        started=time.monotonic()
        def begin():
            if isinstance(interrupt,PlaybackSignal) and interrupt.packet_at is None:
                interrupt.packet_at=time.monotonic()
            first=options.get('_begin_audio')
            if first and not first():return False
            if interrupt.is_set():return False
            if first:
                elapsed=time.monotonic()-started
                self.post('status',f'语音首包就绪 {elapsed:.2f} 秒' if not prepared else
                          f'最终文本核验后首包就绪 {elapsed:.2f} 秒')
            self.post('status','糖糖正在说话')
            return True
        # Only a fully played line or its confirmed translation in this call can
        # be replayed. No user audio, no persistence, no new model request.
        prepared=getattr(interrupt,'prepared',None)
        if prepared:interrupt.prepared=None
        if options.get('_sleep_transition'):
            # Never spin up the synthesizer for a missing sleep/wake clip.
            # Tone shaping normally happens in TTS, which quick clips bypass.
            if not begin():return False
            return quick(text,options,devices,interrupt) and not interrupt.is_set()
        cached=options.get('_replay') if force_lang=='japanese' else None
        # A regular replay option can never supply Mandarin audio. The retry
        # belongs to this turn and must match both the source and the translation.
        if force_lang=='chinese' and isinstance(interrupt,PlaybackSignal) and interrupt.translation:
            prior=interrupt.translation_audio
            interrupt.translation_audio=None
            if prior and prior[0]==interrupt.translation:cached=prior[1]
        if cached and cached[0]==text and cached[1]:
            if not begin():return False
            with Players(devices,interrupt,options['gain'],0) as sinks:
                for block in cached[1]:
                    if interrupt.is_set():return False
                    sinks.write(prosody.shape(block,'neutral',slow=True) if options.get('_slow') else block)
            return not interrupt.is_set()
        if (force_lang in (None,'chinese') and options['voice'] in ('best',ZH_DEFAULT)
                and chosen_sample(text)):
            x=read_clip(HOME/'voice'/(ZH_DEFAULT+'.wav'))
            if not begin():return
            with Players(devices,interrupt,options['gain'],0) as out:out.write(x)
            return
        if not options.get('_slow') and text in QUICK and options['voice']=='best' and force_lang in (None,language(text)):
            if not begin():return
            if quick(text,options,devices,interrupt):return
        self.load()
        if interrupt.is_set() or self.stop.is_set():return
        # Only buffer one natural phrase for validation. Playback of the first
        # phrase overlaps synthesis of the rest on the existing sink threads.
        if force_lang=='japanese':
            pieces=_call_pieces(text,prepared[0][0] if prepared else None)
        elif force_lang=='chinese':
            pieces=list(phrases(text))
        elif all(language(row)=='japanese' for row in text.splitlines() if row.strip()):
            pieces=list(prosody.turns(text))
        else:
            pieces=[part for row in text.splitlines() for part in
                    (prosody.turns(row) if language(row)=='japanese' else phrases(row))]
        if not pieces:raise ValueError('没有可朗读的文字')
        self.post('status','正在合成语音…')
        audible=False
        tail=0
        boundaries=options.get('_boundaries')
        ends=options.get('_ends')
        sent=0
        with Players(devices,interrupt,options['gain'],PREBUFFER) as sinks:
            def write(block):
                nonlocal sent
                sinks.write(block)
                sent+=len(block)
                if options.get('_collect') is not None:options['_collect'].append(block)
            for i,line in enumerate(pieces):
                if interrupt.is_set():return
                lang=force_lang or language(line)
                voice=options['voice']
                tone=prosody.expression(line,options.get('tone','neutral'))
                if lang=='chinese' and voice in ('best',ZH_DEFAULT):
                    voice=ZH_DEFAULT
                    tone=prosody.subdued(tone)
                new_phrase=True
                def emit(samples,style=tone):
                    nonlocal audible,new_phrase,tail
                    if interrupt.is_set() or not len(samples):return
                    audio=prosody.shape(samples,style)
                    if options.get('_slow'):audio=prosody.shape(audio,'neutral',slow=True)
                    if interrupt.is_set():return
                    active=np.flatnonzero(np.abs(audio)>.0001)
                    if not audible:
                        if len(active) and isinstance(interrupt,PlaybackSignal):
                            interrupt.tts_ms=prepared[2] if reuse else round((time.monotonic()-started)*1000)
                        if not len(active) or not begin():return
                        audible=True
                    if new_phrase and len(active):
                        new_phrase=False
                        # Wait for the next valid take so we can count padding
                        # at both edges, including its first codec packet.
                        gap=needed_space(interrupt,sent,prosody.pause(delay,tone),
                                         tail,int(active[0])) if i else 0
                        if boundaries is not None:
                            boundaries.append((sent+gap+int(active[0]),line))
                        tail=len(audio)-int(active[-1])-1
                        if gap:audio=np.pad(audio,(gap,0))
                    elif len(active):tail=len(audio)-int(active[-1])-1
                    else:tail+=len(audio)
                    write(audio)
                if lang=='japanese':
                    style,takes=prosody.delivery(line,tone)
                    take=takes[0]
                    if voice=='best':
                        voice=take.voice
                        seed,temp=take.seed,take.temp
                        if options.get('_vary') and not (options.get('_slow') or cached):
                            seed,temp=prosody.varied_take(self,line,tone,take)
                    else:
                        seed,temp=87,.72
                    delay=prosody.gap(pieces[i-1],line) if i else 0
                else:
                    seed,temp=(187,.63) if voice==ZH_DEFAULT else (187,.62)
                    delay=.20
                spoken=spoken_name(line) if lang=='japanese' else line
                icl=lang=='japanese' and voice!=ZH_DEFAULT
                reuse=(i==0 and force_lang=='japanese' and prepared is not None
                       and prepared[0]==(line,tone,voice,seed,temp))
                if i==0 and prepared:
                    interrupt.preview='used' if reuse else 'different'
                if i==0 and prepared and not reuse:
                    # Final voice or variation may still veto an otherwise
                    # matching preview. Do not speed up on that evidence.
                    self._lead_timing.last='changed'
                    reason='分句' if prepared[0][0]!=line else '语气或音色参数'
                    self.post('status',f'首句预合成未复用，{reason}变化，预合成 {prepared[2]} ms')
                if reuse:
                    self.post('status',f'首句预合成已核验 {prepared[2]} ms，使用本轮语音')
                    for packet in prepared[1]:
                        if interrupt.is_set():return False
                        emit(packet)
                elif force_lang and callable(getattr(type(self.engine),'checked_phrase',None)):
                    if not self.engine.checked_phrase(spoken,emit,voice,lang,
                                                       interrupt,seed,temp,icl,self.post,tone):
                        return False
                else:
                    self.engine.say(spoken,emit,voice,lang=lang,stop=interrupt,seed=seed,
                                    temp=temp,icl=icl,tone=tone)
                if ends is not None and not new_phrase and not interrupt.is_set():
                    ends.append(sent-tail-1)
        return audible
    def attention(self,short):
        if short in ('在吗','你在吗'):
            return self._attention_line(('いるよ。どうしたの？','うん、なに？'))
        # Only a standalone request for attention can play the old clip,
        # at most once per call. Never play it while thinking or on an error.
        if not self._listener_used:
            self._listener_used=True
            return self._attention_line(('うん、聞いてる。',))
        return self._attention_line(('うん、なに？','どうしたの？','うん、話して。'))
    def _attention_line(self,lines):
        choices=[line for line in lines if line!=self._last_attention]
        line=choices[self._attention_index%len(choices)] if choices else lines[0]
        self._attention_index+=1
        self._last_attention=line
        return line
    def respond(self,history,lang,options,devices):
        interrupt=self.turn
        self.reply_tone='neutral'
        source_ja=options.get('translate_ja')
        lesson_mode=options.get('lesson_mode')
        if not lesson_mode and source_ja in FIXED_TRANSLATIONS:return FIXED_TRANSLATIONS[source_ja]
        lang='chinese' if source_ja and lesson_mode!='correct' else 'japanese'
        # Acknowledge a sound check immediately. Never swallow a second question.
        short=companion.compact(history[-1]['content']).lower()
        if not source_ja and CALL_NAME_REQUEST.fullmatch(short):
            return JA_CALL_NAME
        if not source_ja and (LISTEN.fullmatch(short) or short in LISTEN_SHORT):
            return self.attention(short)
        if not source_ja and CHECK.fullmatch(short):
            return 'うん、聞こえてるよ。'
        # Keep streaming enabled. Only unconfirmed GPU work is expendable.
        if self._pressure is not None:
            self._pressure.refresh()
            interrupt.gpu_busy=self._pressure.busy()
        # Await the model silently. Only verified reply audio may reach the line.
        done=queue.Queue(maxsize=2)
        worker=self.dialogue
        if worker:
            worker.company=options.get('_company',False)
            worker.pacing=options.get('_pacing')
        if worker and not source_ja and options.get('voice')=='best' and isinstance(interrupt,PlaybackSignal):
            interrupt.lead_queue=_LeadFeed(done)
        draft=_Draft(interrupt)
        draft.neutral_tone=('waking' if options.get('_waking') else
                            'soft' if options.get('_pacing')=='gentle' else 'neutral')
        snapshot=list(history)
        started=time.monotonic()
        if isinstance(interrupt,PlaybackSignal):interrupt.request_at=started
        def request():
            try:
                if lesson_mode:answer=worker.exchange([],lang,interrupt,translate_ja=source_ja,lesson_mode=lesson_mode)
                elif source_ja:answer=worker.exchange([],lang,interrupt,translate_ja=source_ja)
                else:answer=worker.exchange(snapshot,lang,interrupt) if worker else ask(snapshot,lang,interrupt)
                draft.answer_clock=time.perf_counter()
                arrived=time.monotonic()
                if isinstance(interrupt,PlaybackSignal) and not interrupt.is_set():interrupt.answer_at=arrived
                draft.finish(answer,worker)
                done.put((True,answer,arrived))
            except Exception as ex:
                draft.final=''
                done.put((False,ex,time.monotonic()))
        request_thread=threading.Thread(target=request,daemon=True)
        request_thread.start()
        if options.get('voice')=='best' and not interrupt.is_set():self.warm_after_idle()
        pending_lead=lead_at=None
        while not interrupt.is_set() and time.monotonic()-started<15:
            try:
                # A final packet wakes us immediately, including during the
                # grace interval. Only the speculative synthesis has a timer.
                timeout=.012 if getattr(interrupt,'lead_queue',None) is not None else .035
                if pending_lead is not None:
                    left=due-time.perf_counter()
                    if left>0:
                        timeout=min(timeout,left)
                    elif done.empty() and draft.final is None and interrupt.answer_at is None:
                        line,tone=pending_lead
                        pending_lead=None
                        interrupt.preview='skipped'
                        try:self.prepare_lead(interrupt,line,tone,started+14.8,draft,vary=options.get('_predict_vary',True))
                        except (RuntimeError,OSError,ValueError):
                            self.post('status','首句预合成跳过，保留最终回答')
                        if interrupt.is_set():break
                ok,res,arrived=done.get(timeout=timeout)
                if interrupt.is_set():return ''
                if ok is None:
                    if not done.empty() or draft.final is not None or interrupt.answer_at is not None:continue
                    line,tone=res
                    if tone=='neutral':tone=draft.neutral_tone
                    lead_at=arrived
                    busy=self._pressure.busy() if self._pressure is not None else None
                    last=getattr(self.engine,'_last_audio',None)
                    age=time.monotonic()-last if type(last) in (float,int) else None
                    ready=(self.engine is not None and not (self._warm and self._warm.is_alive())
                           and (age is None or 0<=age<50))
                    wait_ms=self._lead_timing.delay_ms(line,tone,interrupt,busy=busy,
                                    warm=age is not None and 0<=age<45,ready=ready)
                    due=lead_at+wait_ms/1000
                    pending_lead=(line,tone)
                    interrupt.preview='short'
                    self.post('status',f'Gemini 流式首句 {time.monotonic()-started:.2f} 秒，预合成观察 {wait_ms} ms')
                    continue
                if not ok:
                    if isinstance(interrupt,PlaybackSignal):interrupt.prepared=None
                    raise res
                if pending_lead is not None:
                    self.post('status','短流已完成，直接合成最终回答')
                self.reply_tone=safe_tone(getattr(worker,'tone',None))
                interrupt.finish_reason=getattr(worker,'finish_reason','')
                stages=getattr(worker,'stages',None)
                if isinstance(stages,dict):interrupt.stages=stages
                network=getattr(interrupt,'network',None)
                if network:
                    self.post('status',getattr(interrupt,'served_model','模型未确认')+' 耗时与用量 '+ ' '.join(f'{k}={v}' for k,v in network.items()))
                preview_wait=round((time.monotonic()-arrived)*1000)
                if preview_wait>=100:
                    self.post('status',f'模型完成至接收 {preview_wait} ms')
                if draft.is_set() or interrupt.finish_reason not in ('','STOP','stop'):
                    interrupt.prepared=None
                if interrupt.finish_reason=='unavailable':
                    stage=stages.get('gemini') if isinstance(stages,dict) else None
                    code=stage.get('outcome') if isinstance(stage,dict) else None
                    if not isinstance(code,str) or not re.fullmatch(
                            r'timeout|connect_timeout|deadline|tls|proxy|connect|unavailable|invalid|http_[1-5][0-9]{2}',code):
                        code='unavailable'
                    self.post('status','通话生成异常 Gemini '+code)
                    if code in ('timeout','connect_timeout','deadline'):raise TimeoutError('通话等待超时')
                    raise RuntimeError('通话模型暂不可用')
                route=getattr(worker,'route','')
                if route=='gemini-backup':interrupt.prepared=None
                if lead_at is not None and res and options.get('_predict_vary',True):
                    self._lead_timing.observe(interrupt,draft,draft.answer_clock-lead_at,route)
                else:self._lead_timing.last=None
                # Validate the result in run() before clearing the incident.
                # Hearing checks, local audio and filtered replies do not count.
                if route!='local' and res and interrupt.finish_reason!='content_filter':
                    interrupt.online='translation' if source_ja else 'call'
                source={'trio':'GPT → DeepSeek → Gemini','trio-partial':'Gemini（部分协作）'}.get(route,
                    route if route in ('flash','gemini-fallback','gemini','gemini-backup','local') else '通话模型')
                self.post('status',f'已生成回答 {source} {arrived-started:.2f} 秒')
                return res
            except queue.Empty:
                continue
        if worker:
            if interrupt.is_set() and not self.stop.is_set() and callable(getattr(type(worker),'interrupt',None)):
                if worker.interrupt(interrupt,request_thread):
                    self.post('status','已撤回旧请求，保留本次通话工作进程')
            else:worker.close()
        if not interrupt.is_set():raise TimeoutError('语音回复超时')
        if not self.stop.is_set():self.post('status','已确认新的话语，撤销上一轮回答')
        return ''
    def preview(self,options,source=False):
        device=options['monitor']
        if source:
            key=options['voice']
            if key=='best':key=PREFERRED[language(options['text'])]
            self.post('status','播放参考片段 · '+VOICES[key]['label'])
            x=read_clip(reference_path(key))
            with Players([device],self.stop,options['gain'],0) as pl:pl.write(x)
        else:self.speech(options['text'],options,[device])
    def run(self,selection,options,listen_only=False):
        self._listener_used=False
        self._attention_index=0
        self._last_attention=""
        if not still_valid(selection):raise RuntimeError('QQ 窗口已变更，请重新选取')
        import sys
        if str(RELAY) not in sys.path:sys.path.insert(0,str(RELAY))
        from memory import private_turn
        # Preview remains available explicitly in the panel. A live call,
        # including a reattachment or legacy selection, uses the QQ wire only.
        devices=[]
        # Legacy panel and saved selections cannot change the live call language.
        # Preview and listen-only operations remain independent.
        if options.get('greeting') and language(options['greeting'])!='japanese':
            options=dict(options,greeting=JA_HELLO)
        last_ja=None
        partial_ja=False
        replay=None
        finished_ja=interrupted=None
        translations=TranslationContext()
        verified=options.get('_owner_verified') is True and not listen_only
        book=lesson.PhraseBook(verified=verified)
        fragment_entry=None
        recent_piece=None
        self.turn=PlaybackSignal()
        opener_stop=self.turn
        inbox=CallInput(self,listen_only)
        # A transient device failure can reattach the daemon to the same
        # verified call. Only that explicit retry keeps the sleep gate.
        if (not listen_only and options.get('_reattaching') and not options.get('greeting')
                and self._sleep_selection==selection):
            inbox.sleeping=True
            inbox.company.active=self._sleep_company
            inbox.wake_by_name=self._sleep_by_name
        else:
            self._sleep_selection=None
            self._sleep_company=False
            self._sleep_by_name=False
        self._delivery_history=None
        self._lead_timing=_LeadTiming()

        cached_file=HOME/'voice'/'hello_ja_p.wav'
        cached=None
        if (options.get('cached') and options.get('greeting')==JA_HELLO
                and options['voice']=='best' and not listen_only):
            try:cached=read_clip(cached_file)
            except (OSError,RuntimeError,ValueError):
                self.post('status','开场音频不可用，改用实时合成')
        opener=None
        opener_errors=[]
        def opening():
            try:
                if opener_stop.wait(.20) or self.stop.is_set() or not still_valid(selection):return
                self.post('status','糖糖正在说话')
                with Players(devices,opener_stop,options['gain']*.72,.1) as pl:
                    pl.write(cached)
                if not opener_stop.is_set():self.post('status','开场语音已播放完毕')
            except Exception as exc:
                opener_errors.append(exc)
        if not listen_only:
            wire=outputs()[1]
            if wire is None:raise RuntimeError('未找到 VB-Audio Cable A')
            devices.append(wire)
            if self.stop.is_set():return
        if not self.asr:
            self.post('status','正在加载本机识别模型…')
            self.asr=Recognizer()
        history=[]
        last_delivery=None
        pending=None
        wake_until=0.
        metric=None
        from notice_gate import NoticeGate
        if verified:
            import outreach
            notices=NoticeGate('call',outreach.DATABASE)
        else:
            if not hasattr(self,'_panel_notices'):self._panel_notices=NoticeGate('call')
            notices=self._panel_notices
        self._outage=notices.active
        if self.stop.is_set():return
        self.capture=Capture(selection[0])
        pressure=getattr(self.capture,'pressure',None)
        if verified and options.get('voice')=='best' and isinstance(pressure,GpuPressure):
            self._pressure=pressure
        failed=[]
        self.gate.clear()
        if options.get('greeting') and not listen_only:self.gate.set()
        def ear():
            try:
                self.capture.listen(self.stop,self.gate,inbox.enqueue,lambda db:self.post('level',db),
                    options['threshold'],gap=.42,on_voice=None if listen_only else inbox.onset)
            except Exception as exc:
                if not self.stop.is_set():
                    failed.append(exc)
                    self.stop.set()
                    self.turn.set()
        def decode():
            try:inbox.decode()
            except Exception as exc:
                if not inbox.closed.is_set() and not self.stop.is_set():
                    failed.append(exc)
                    self.cancel()
        def watch():
            while not self.stop.wait(.4):
                if not still_valid(selection):
                    failed.append(RuntimeError('QQ 窗口已关闭，已停止取声'))
                    self.cancel()
                    return
        listener=threading.Thread(target=ear,daemon=True)
        watcher=threading.Thread(target=watch,daemon=True)
        decoder=threading.Thread(target=decode,daemon=True)
        decoder.start()
        listener.start()
        watcher.start()
        sleep_ready='睡眠陪伴中 · 说「糖糖，我醒了」或「退出陪睡模式」'
        sleep_named='睡眠陪伴中 · 叫「糖糖」或「あめちゃん」即可唤醒'
        ready='只听测试中 · 不发送文字' if listen_only else '通话中 · 正在听'
        self.post('status',ready)
        if inbox.sleeping:
            ready=sleep_named if inbox.wake_by_name else sleep_ready
            self.post('status',ready)
        try:
            if not listen_only:
                if cached is not None:
                    opener=threading.Thread(target=opening,daemon=True)
                    opener.start()
                self.dialogue=Dialogue()
                if not inbox.sleeping:self.dialogue.warm()
                if cached is not None and not self.stop.is_set():
                    self.prewarm()
            if options.get('greeting') and not listen_only:
                greeting_ok=True
                if opener:
                    opener.join()
                    if opener_errors:raise RuntimeError('开场语音输出失败') from opener_errors[0]
                else:
                    if self.stop.wait(.40):return
                    greeting_ok=self.speech(options['greeting'],options,devices,'japanese') is not False
                if greeting_ok and not opener_stop.is_set():history.append({'role':'assistant','content':options['greeting']})
                if greeting_ok and language(options['greeting'])=='japanese':
                    if not opener_stop.is_set():
                        last_ja=finished_ja=inbox.audible_ja=options['greeting']
                    elif opener_stop.audible.is_set():
                        partial_ja=True
                self.gate.clear()
                self.post('status',ready)
            sleep_idle=None
            dormant=False
            while not self.stop.is_set():
                if metric is not None:
                    metric.report()
                    metric=None
                try:token,text,(action,company,pacing),recognized=inbox.words.get(timeout=.25 if inbox.sleeping else .10)
                except queue.Empty:
                    if inbox.sleeping:
                        # No concurrent synthesis on this serial consumer. Keep
                        # only local ASR warm. The wake reply is a cached clip.
                        if sleep_idle is None:sleep_idle=time.monotonic()
                        if time.monotonic()-sleep_idle>=60:
                            self._voice_dormant=True
                            if self.engine is not None:self.release_engine()
                            if self.dialogue and not dormant:
                                self.dialogue.close()
                                dormant=True
                        continue
                    if verified and options.get('voice')=='best' and inbox.sounding:
                        self.prime_during_speech(inbox)
                    if not inbox.begin_note():continue
                    try:
                        if not still_valid(selection):break
                        spoken=self.speech(companion.NOTE,dict(options,tone='soft',
                            _begin_audio=lambda:still_valid(selection)),devices,'japanese')
                        if spoken is not False and not self.turn.is_set():
                            last_ja=finished_ja=inbox.audible_ja=companion.NOTE
                            partial_ja=False
                            replay=None
                            translations=TranslationContext()
                            self.post('message',('糖糖',companion.NOTE))
                    except Exception as exc:
                        self.post('status','陪伴短句已跳过 '+type(exc).__name__)
                    finally:
                        with inbox.lock:inbox.nudging=False
                    continue
                self.post('level',-80)
                sleep_idle=None
                dormant=False
                if action in ('sleep','sleep_quiet'):
                    if self._warm and self._warm.is_alive():
                        self._voice_dormant=True
                        self._need_voice.set()
                    # Count from the sleep command, including the first quiet poll.
                    sleep_idle=time.monotonic()
                    ready=sleep_named if inbox.wake_by_name else sleep_ready
                    partial_ja=False
                    wake_until=0.
                    pending=interrupted=fragment_entry=last_ja=finished_ja=replay=None
                    inbox.audible_ja=None
                    translations=TranslationContext()
                elif action in ('awake','enter','leave','occasional','quiet'):
                    if action=='awake':wake_until=recognized+90
                    ready='陪伴通话中 · 叫糖糖或说「继续正常聊天」' if company else '通话中 · 正在听'
                # The recognition language never selects the reply language.
                requested=language_request(text) if text and not listen_only else None
                short=companion.compact(text)
                pause=action in ('quiet','sleep_quiet') or PAUSE.fullmatch(short)
                aside=(LISTEN.fullmatch(short) or short in LISTEN_SHORT or CHECK.fullmatch(short)
                       or CALL_NAME_REQUEST.fullmatch(short.lower()))
                private=bool(text and not listen_only and private_turn(text))
                mode=action or (lesson.request(text) if text and not listen_only and not private else None)
                previous_lookup=translations.retry
                # Resolve before checking the token: a rapid second request can
                # cancel playback but must not erase the word it refers to.
                control=mode or private or requested or pause or aside or CANCEL.fullmatch(short) or RESUME.fullmatch(short)
                kind,source=(translations.resolve(text,recognized,last_ja,allow_fragment=not control)
                             if not listen_only and mode not in lesson.BOOK_MODES else (None,None))
                if mode=='word':
                    source=lesson.word(finished_ja,previous_lookup,recognized)
                    if source:
                        kind,mode='指定词句',None
                        translations.retry=(source,recognized+18)
                translate=kind is not None
                if kind=='分段词句' and fragment_entry and history and history[-1] is fragment_entry[0]:
                    history.pop()
                    pending=fragment_entry[1]
                entry={'role':'user','content':text}
                fragment_entry=(entry,pending) if translations.fragment else None
                if private:
                    partial_ja=False
                    pending=interrupted=finished_ja=last_ja=None
                    inbox.audible_ja=None
                    replay=None
                    translations=TranslationContext()
                elif text and not listen_only and not (mode or requested or translate or pause or aside):
                    if CANCEL.fullmatch(short):
                        pending=interrupted=None
                    elif RESUME.fullmatch(short):
                        pending=next((p for p in (pending,interrupted) if p and recognized<p[1]),None)
                        interrupted=None
                    else:
                        pending=(text[:200],recognized+120)
                # If a new fragment superseded an unanswered thought, keep both
                # together. Never bridge privacy, commands, corrections or a
                # completed assistant turn. Quotes and translation resolve first.
                lookup_piece=translations.fragment and (translations.fragment[0] in FIXED_TRANSLATIONS
                                or translations.fragment[0] in (last_ja or ''))
                normal=not (listen_only or control or translate or lookup_piece)
                # One adjacent, fully delivered reply only. No cue, private turn,
                # sleep, translation, stale draft or failed attempt can carry it on.
                previous_tone=None
                if (normal and last_delivery and recognized<=last_delivery[2]
                        and history and history[-1] is last_delivery[0]):
                    previous_tone=last_delivery[1]
                last_delivery=None
                with inbox.lock:
                    if token in inbox.doubtful:normal=False
                    inbox.doubtful.discard(token)
                if normal and recent_piece and history and history[-1] is recent_piece[0]:
                    prev,at=recent_piece
                    if joinable(prev['content'],text,recognized-at):
                        history.pop()
                        text=prev['content'].rstrip()+' '+text
                        entry['content']=text
                        if private_turn(text):
                            normal=False
                            private=True
                            partial_ja=False
                            pending=interrupted=finished_ja=last_ja=fragment_entry=None
                            inbox.audible_ja=None
                            replay=None
                            translations=TranslationContext()
                        else:pending=(text[:200],recognized+120)
                        self.post('status','已合并尚未回答的连续话语')
                # "I wasn't done" can sit between two halves of one
                # unanswered thought. Keep its original deadline and all
                # joinable() guards, including privacy and changed intent.
                if not (pause and not private and _UNFINISHED.search(short)):
                    recent_piece=(entry,recognized) if normal else None
                if not normal:pacing=None
                if not inbox.current(token,translation=source if translate else None):
                    if text and not listen_only and not (private or mode or requested or translate or pause):
                        history.append(entry)
                        history=history[-12:]
                    continue
                if text and not self.stop.is_set():
                    self.post('message',('对方',text))
                    if not listen_only:
                        if pause or (action=='sleep' and inbox.hush_sleep):
                            with inbox.lock:inbox.waiting=False
                            try:contact()
                            except Exception:self.post('message',('提示','等待状态暂时不可用'))
                            self.post('status',ready)
                            continue
                        lang='japanese'
                        if not (private or mode or translate or requested):history.append(entry)
                        if verified and not (private or mode or translate or requested or aside):
                            metric=self.turn
                            if previous_tone and not self.turn.asr_uncertain:
                                self.turn.previous_tone=previous_tone
                        failed_reply=unavailable=False
                        memory_text=text
                        try:
                            if action in ('sleep','awake'):
                                reply=companion.SLEEP_ACK if action=='sleep' else companion.WAKE_ACK
                            elif action in companion.ACK:
                                reply=self.attention(short) if action=='wake' else companion.ACK[action]
                            elif mode in lesson.BOOK_MODES:
                                if not still_valid(selection):break
                                reply=book.reply(mode,finished_ja,translations.retry,translations.completed,recognized)
                            elif mode in ('repeat','slow'):
                                reply=finished_ja or 'まだ最後まで話してないよ。どの話？'
                            elif mode=='normal':
                                reply='うん、いつもの速さで話すね。'
                            elif mode=='word':
                                reply='どの言葉？その部分だけ言ってみて。'
                            elif mode in ('why','correct'):
                                source=lesson.correction_source(history) if mode=='correct' else finished_ja
                                if source:
                                    lang='japanese' if mode=='correct' else 'chinese'
                                    reply=self.respond([entry],lang,dict(options,translate_ja=source,lesson_mode=mode),devices)
                                    if not reply or language(reply)!=lang:raise ValueError('invalid lesson output')
                                else:reply='日本語でもう一度言ってみて。' if mode=='correct' else 'どの言い方のこと？'
                            elif translate:
                                if source:
                                    self.post('status','正在翻译日语 · '+kind)
                                    # Only a short, uninterrupted repeat can reuse a
                                    # completed translation. No recording or diary entry.
                                    if translations.completed:
                                        self.post('status','复用本通刚播完的译文')
                                        reply=translations.completed
                                    else:
                                        reply=self.respond([entry],'chinese',dict(options,translate_ja=source),devices)
                                    if reply and (language(reply)!='chinese' or not re.search('[一-鿿]',reply)):
                                        raise ValueError('invalid translation')
                                    lang='chinese'
                                elif partial_ja:
                                    reply='刚才那句没说完。你听到的是哪个词？'
                                    lang='chinese'
                                else:reply='まだ何も言ってないよ。どの話？'
                            elif requested:
                                reply=JA_ONLY if requested=='chinese' else 'うん、日本語で話すね。'
                            else:
                                # A trailing filler is often the first half of the
                                # question. No cue or upstream work during this gap.
                                if normal or (lookup_piece and not control and not self.turn.asr_uncertain):
                                    window=continuation_window(text,short,pacing,lookup=bool(lookup_piece))
                                    # ASR and queue time already gave the caller
                                    # room to continue. Do not wait twice.
                                    spent=((self.turn.queue_ms or 0)+(self.turn.asr_ms or 0))/1000
                                    remaining=window-(time.monotonic()-recognized)-spent
                                    if remaining>0 and self.turn.wait(remaining):continue
                                    if not inbox.current(token,check_only=True):continue
                                self.post('status','等待机器人回复…')
                                context=history+[entry] if private else resume_history(history,pending or interrupted,short)
                                if (context is not history and pending and len(pending)>3
                                        and pending[3]=='retry' and not private):
                                    memory_text=pending[0]
                                reply=self.respond(context,lang,dict(options,_company=company,_pacing=pacing,_waking=recognized<wake_until,
                                                                         _predict_vary=not (aside or private)),devices)
                                if reply and not re.search('[ぁ-ゖァ-ヺ]',reply):
                                    raise ValueError('invalid Japanese reply')
                        except Exception as exc:
                            if self.turn.is_set() or self.stop.is_set():continue
                            self.turn.translation=None
                            failed_reply=True
                            self.turn.outcome='unavailable' if self.turn.finish_reason=='unavailable' else 'failed'
                            if history and history[-1] is entry:history.pop()
                            retryable=bool(pending and pending[1]>time.monotonic() and
                                           not (private or mode or requested or translate or aside))
                            if retryable:
                                pending=(pending[0],time.monotonic()+120,pending[2] if len(pending)>2 else '','retry')
                            self.post('status','通话生成失败 '+type(exc).__name__)
                            unavailable=(self.turn.finish_reason=='unavailable' or
                                         isinstance(exc,(TimeoutError,ConnectionError,RuntimeError,json.JSONDecodeError)))
                            lang='japanese'
                            reply='ごめん、うまく訳せなかった。' if translate else (
                                CONNECTION_NOTICE if unavailable else 'ごめん、うまく返せなかった。')
                        if self.stop.is_set():break
                        if self.turn.is_set():continue
                        # A complete translation command needs no filler gap.
                        # For ordinary answers count ASR and queue time too.
                        immediate=translate and source and not failed_reply
                        spent=((self.turn.queue_ms or 0)+(self.turn.asr_ms or 0))/1000
                        remaining=0. if immediate else timing(text)[0]-(time.monotonic()-recognized)-spent
                        if remaining>0 and self.turn.wait(remaining):continue
                        if not inbox.current(token,check_only=True):continue
                        if not still_valid(selection):break
                        if unavailable:
                            # Reserve only a current turn, before playback can begin.
                            warn=notices.reserve(translation=bool(translate or mode in ('why','correct')))
                            self._outage=notices.active
                            if not warn:
                                # End the failed turn without blocking the next one.
                                with inbox.lock:
                                    inbox.waiting=inbox.playing=False
                                try:contact()
                                except Exception:self.post('message',('提示','通话状态暂不可用'))
                                self.post('status',ready)
                                continue
                            if self.stop.is_set() or not inbox.current(token,check_only=True):continue
                        elif not failed_reply and self.turn.online:
                            notices.recovered(translation=self.turn.online=='translation')
                            self._outage=notices.active
                        if failed_reply:
                            self.post('message',('提示','对话请求失败，本轮不写入新记忆。'))
                        if reply:
                            self.post('message',('糖糖',reply))
                            tone='neutral' if mode or requested or failed_reply else self.reply_tone
                            if action in ('sleep','awake'):tone='soft'
                            if (tone=='neutral' and recognized<wake_until and
                                    not (mode or requested or failed_reply or translate or private or aside)):
                                tone='waking'
                            if tone=='neutral' and pacing=='gentle' and not (mode or requested or failed_reply or translate):
                                tone='soft'
                            # A VAD onset during synthesis is tentative. Only switch to
                            # immediate interruption once actual audio is available.
                            def begin_audio(seq=token):
                                return inbox.current(seq,play=True)
                            replaying=mode in ('repeat','slow') and bool(finished_ja)
                            remember_line=(not (private or mode or translate or failed_reply)
                                           or action in ('enter','leave','occasional','awake')
                                           or (mode=='book_read' and book.read_ok and not failed_reply))
                            translating=bool(translate and source and lang=='chinese' and not failed_reply)
                            zh_replay=translations.audio if translating and reply==translations.completed else None
                            if zh_replay:self.turn.translation_audio=(source,zh_replay)
                            collect=[] if (lang=='japanese' and remember_line) or (translating and not zh_replay) else None
                            boundaries=[] if collect is not None else None
                            ends=[] if collect is not None else None
                            vary=not (mode or requested or failed_reply or translate or aside or private
                                      or CALL_NAME_REQUEST.fullmatch(short.lower()))
                            try:
                                transition=action in ('sleep','awake')
                                play_opts=(dict(options,gain=options['gain']*(.72 if action=='sleep' else .84))
                                           if transition else options)
                                spoken=self.speech(reply,dict(play_opts,tone=tone,_begin_audio=begin_audio,
                                        _vary=vary,_sleep_transition=transition,
                                        _slow=mode=='slow' and replaying,_replay=replay if replaying else None,
                                        _collect=collect,_boundaries=boundaries,_ends=ends),devices,lang)
                            except (OSError,RuntimeError,ValueError,PortAudioError) as exc:
                                if action not in ('sleep','awake'):
                                    if not self.turn.is_set():self.turn.outcome='failed'
                                    raise
                                # The gate already changed in the decoder. Never let
                                # an unavailable acknowledgement open it or cause
                                # a second spoken fallback in sleep mode.
                                self.post('status','休息提示音已跳过 '+type(exc).__name__)
                                spoken=False
                            finally:
                                with inbox.lock:
                                    inbox.waiting=inbox.playing=False
                                    inbox.last_sound=time.monotonic()
                                sig=self.turn
                                if translating:
                                    zh_timing='未出声'
                                    if sig.first_wire_at is not None:
                                        zh_timing=('首声 %.2f 秒'%(sig.first_wire_at-sig.voice_end_at)
                                                if sig.voice_end_at is not None else '已输出')
                                    self.post('status','中文翻译 '+('复播 ' if zh_replay else '')+zh_timing+
                                              ('，已被打断' if sig.is_set() else ''))
                                if sig.audible.is_set():recent_piece=None
                                if sig.audible.is_set() or sig.wire_underruns:
                                    self.post('status',f'虚拟输出 欠载 {sig.wire_underruns} 次 暂停填充 {sig.wire_hold_ms} ms 等待填充 {sig.wire_wait_ms} ms '
                                              f'最长写入间隔 {sig.wire_interval_ms} ms 最长等音 {sig.wire_gap_ms} ms '
                                              f'接缝修整 {sig.wire_edge_fixes} 次 限幅 {sig.wire_limited} 样本')
                            # Keep only this call's last audible line. A cut-off line can
                            # be translated, but a queued or cancelled draft cannot.
                            complete=spoken is not False and not self.turn.is_set()
                            if not failed_reply and complete:
                                self.turn.outcome='content_filter' if self.turn.finish_reason=='content_filter' else 'complete'
                            parts=delivered_parts(boundaries,ends,self.turn.wire_sample) if not complete else []
                            if remember_line and (complete or self.turn.audible.is_set()):
                                heard=reply if complete else (parts[-1] if parts else '')
                                partial_ja=not complete
                                last_ja=heard if lang=='japanese' and language(heard)=='japanese' else None
                                inbox.audible_ja=last_ja
                                finished_ja=last_ja if complete else None
                                replay=(finished_ja,collect) if finished_ja and collect else None
                                translations=TranslationContext()
                            if spoken is False and not self.turn.is_set() and not self.stop.is_set():
                                if not failed_reply:self.turn.outcome='silent'
                                self.post('status','本轮合成没有有效语音，不写入记忆')
                                if (not failed_reply and pending and pending[1]>time.monotonic()
                                        and not (private or mode or requested or translate or aside)
                                        and self.turn.finish_reason!='content_filter'):
                                    # The model answered but the audio could not be played.
                                    # Keep the user's question, not the unheard answer.
                                    if history and history[-1] is entry:history.pop()
                                    pending=(pending[0],time.monotonic()+120,'','retry')
                            elif not self.turn.is_set() and not self.stop.is_set():
                                self.post('status','通话故障提示播放完成' if failed_reply else '本轮回答播放完成')
                                if translate and lang=='chinese' and source and not failed_reply:
                                    # Reuse only verified playback, in memory, for the same
                                    # source within the existing 18 s retry window.
                                    if collect and self.turn.first_wire_at is not None and sum(map(len,collect))<=360000:
                                        translations.audio=(reply,collect)
                                    translations.completed=reply
                                    translations.retry=(source,time.monotonic()+18)
                                    self.post('status','中文译音播放完成')
                                if not (private or mode or translate or requested or failed_reply):
                                    if not aside:pending=None
                                    if RESUME.fullmatch(short):interrupted=None
                                    history.append({'role':'assistant','content':reply})
                                    if (verified and normal and self.turn.first_wire_at is not None
                                            and self.turn.outcome=='complete' and not self.turn.asr_uncertain
                                            and getattr(self.turn,'served_model',None)):
                                        last_delivery=(history[-1],prosody.expression(reply,tone),time.monotonic()+90)
                                    history=history[-12:]
                                try:
                                    contact()
                                    if not (private or mode or requested or translate or failed_reply or self.turn.asr_uncertain):
                                        contact(memory_text,reply)
                                except Exception:self.post('message',('提示','本轮记忆未写入'))
                            elif not self.stop.is_set():
                                if pending and not (private or mode or requested or translate or aside or failed_reply):
                                    pending=resume_point(pending,parts,bool(RESUME.fullmatch(short)))
                                    interrupted=pending
                                self.post('status','对方插话，停止本轮朗读')
                if not self.stop.is_set():
                    self.gate.clear()
                    self.post('status',ready)
        finally:
            if metric is not None:metric.report(ending=True)
            inbox.closed.set()
            self.cancel()
            listener.join(2)
            decoder.join(2)
            if inbox.sleeping and not listen_only:
                self._sleep_selection=selection
                self._sleep_company=inbox.company.active
                self._sleep_by_name=inbox.wake_by_name
            else:
                self._sleep_selection=None
                self._sleep_company=False
                self._sleep_by_name=False
            if decoder.is_alive():self.asr=None
            watcher.join(2)
            if verified and not listen_only:
                try:
                    from turn_metrics import recent,call_summary
                    overview=call_summary(recent(),inbox.run_ms)
                    if overview:self.post('status','本次通话统计  '+'  |  '.join(overview))
                except Exception:pass
            self.capture=None
            self._pressure=None
            if opener:opener.join(1)
            if self.dialogue:self.dialogue.close()
            self.dialogue=None
            self.turn=self.stop
            self.post('level',-80)
        if failed:raise failed[0]
