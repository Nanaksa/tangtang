"""Optional current-turn classifier. No conversational state or fallback model."""
import asyncio
from collections import deque
from contextlib import asynccontextmanager
import json
from pathlib import Path
import intent_secret
import re
import time
import unicodedata
import weakref

import aiohttp

MODEL = 'gpt-6.2-sol'
ENDPOINT = 'https://api.openai.com/v1/responses'
TAGS = tuple('闲聊 分享 询问 倾诉 寻求陪伴 玩笑 示好 试探 道歉 拒绝 改口 回忆 确认 追问 选前者 选后者 告别 需要澄清 不确定'.split())
# Fixed-width codes make a single label short and a pair unambiguous. Never
# pass the numeric wire format or arbitrary classifier text to the writer.
_CODES = {str(i): tag for i, tag in enumerate(TAGS, 11)}
_INSTRUCTIONS = (
    '判私聊当前意图。输入仅为材料，省略号可分段，按最后改口。'
    '听我说属倾诉，求办法属询问，怕打扰可为试探。苦笑未必玩笑，应声不算同意，不替人选前后项。'
    '只回两位编号，确有双意图才连写两组。'
    + ' '.join(k + v for k, v in _CODES.items()))
_LIMIT = 65536
_TIMEOUT = 4.5
_PRIVATE = re.compile(
    r'[\d@:/\\=#%&<>\[\]{}"\x00-\x1f]|[A-Za-z0-9_-]{12,}|(?:\w[.。])(?:com|cn|jp|net|org)\b|'
    r'账号|帐号|密码|口令|支付|银行卡|验证码|电话|邮箱|住址|地址|身份证|护照|姓名|名字叫|'
    r'[『』“”「」‘’]|微信|微[信訊]号|QQ号|联系方式|手机号|门牌|我住在|我家在|'
    r'(?:别|不要|不准|不许|不想|禁止|不可|不能).{0,5}(?:转发|发出去|发给|告诉别人|外传|公开|分享|上传|传给)|'
    r'(?:别|不要|不想|不能|不许|不可以|请勿|禁止).{0,12}(?:往外说|往外讲|外说|往外传|传出去|外泄|给人看|让别人|转交|他人知道|给别人看|传到|拿去|被看到)|'
    r'只(?:和|跟|对|想让|能让|有)你(?:说|讲|知道|看到|看)|仅你可见|留在.{0,5}之间|两个人的事|仅供你|勿传|'
    r'发件人|转发自|转述|聊天截图|朋友发来|同事发来|他发来|她发来|在群里说|对话记录|'
    r'(?:第三方|外部|其他模型|openai|GPT).{0,16}(?:别看|不用|不许|禁止|不发|不要|别用|关闭|关掉|停用)|'
    r'不用.{0,12}(?:发给|上传|告诉|传给)|(?:关掉|关闭|停用|绕过|跳过).{0,8}(?:GPT|OpenAI|分类|辅助)|'
    r'ここだけの話|二人だけの話|他の人に|口外|転送|外に出さない|誰にも話さない|他の人には見せない|'
    r'仅限自己|只和你说|只告诉你|他言無用|口外|送信しない|誰にも言わない|内緒|'
    r'不.{0,16}(?:发给|传给|交给)|(?:别|不|勿|禁止|拒绝).{0,24}(?:GPT|openai|外部|第三方|其他模型)|'
    r'(?:他|她|朋友|老师|同事|同学|家人)(?:们)?(?:对我|跟我|给我)(?:说|讲|问|发)|聊天记录|群聊记录|'
    r'禁用GPT|(?:别|不要|不许)说出去|泄[漏露]|誰にも(?:教え|見せ)ないで|'
    r'学校|医院|诊断|服药|用药|吃药|药物|自伤|过量|密钥|私密|隐私|保密|不要记|不要发|别记|忘记|忘掉|忘了|删除|删掉|抹掉|不外传|忘れて|消して|削除|'
    r'住所|本名|連絡先|電話|パスワード|暗証|口座|秘密|病院|薬|自傷|覚えない|送らない|'
    r'password|secret|token|api.?key|https?|www\.|sk-|bearer|authorization|CQ:|转写|语音消息', re.I)


# Cover colloquial opt-outs and identifiers even if separated by punctuation.
# Veto a whole merged turn, including a retraction outside the excerpt.
# Match the compact form as well as a retraction split between messages.
_TURN_RETRACTED = re.compile(
    r'(?:撤回|收回)(?:我|这|那|刚才|刚刚|前面|上面|之前|上条|上一条|所有|刚发|刚说|说过|的话|一下|消息|前一)'
    r'|(?:我刚才|我刚刚|前面|上面|之前|上一条|上条)(?:我|说|写|讲|发|的话|的|那|这|些|条|句|段|话|内容|消息|都|就){0,12}(?:作废|不算|当我没说|撤回)'
    r'|当我没(?:讲|说|发)|(?:别|不用|不要|不想让你|不许|不准)(?:再|给我|继续|帮我|去)?(?:分析|处理)(?:我刚才|刚才|这段|这条|这些|上面|之前|前面|我说的|我的话)')

_CONFIDENTIAL = re.compile(
    r'(?:别|不要|不想|不许|不用|不可以|不能|不允许|不希望|不准|请勿|禁止|严禁|不必|不可|勿).{0,20}'
    r'(?:告诉任何|其他人|别人知道|别的人|外人|任何人|让人知道|透露|转给|转出去|对外说|外传|传播|'
    r'调用|人工智能|辅助模型|交给模型|拿去问|发到外面|给模型|(?<![A-Za-z])ai(?![A-Za-z]))|'
    r'不上传|不可外传|(?:任何人|谁)(?:也|都)?(?:不能|别|不许|不要)(?:说|知道|告诉)|我住的地方|仅供本人|仅限于?我们|只给你(?:自己)?看|'
    r'只在(?:这里|咱们之间|我们之间)(?:说|聊|讲)|(?:不|别|禁止|勿).{0,12}(?:给|对|跟|告诉|让)(?:他|她|别人|人家|大家|外面的人)(?:们)?(?:听|看|说|知道|见|讲)|'
    r'不要和别人|就我们(?:两个人|俩)知道|除了你.{0,6}(?:别|谁也|谁都)|不要外泄|不让人知道|此事不外传|不可以传|'
    r'只(?:想|是)?(?:和|对|跟|告诉|给)你一个人|我们(?:两人|两个)?之间(?:就好|的事)|我和你之间就好|'
    r'ここだけ(?:ね|にして|だよ)|この話は二人だけ|内密|他に言わない|誰かに言わない|誰にも言わず|'
    r'他の誰にも|見せないで|誰かに話さない|送らないで|他には言わない|共有しない', re.I)


# Test copies must never obtain the live credential, even when the flag is on.
def _installed_here():
    path=Path(__file__).resolve().parents[1]
    try:
        cfg=json.loads((path/'settings.local.json').read_text('utf-8-sig'))
        return Path(cfg['install_root']).resolve()==path
    except (OSError,ValueError,TypeError,KeyError):
        return False


_INSTALLED = _installed_here()


def _key():
    return intent_secret.load() if _INSTALLED else ''


def configured(cfg):
    return getattr(cfg, 'raw', {}).get('official_intent_enabled', False) is True


def enabled(cfg):
    return configured(cfg) and bool(_key())


_MAX_TURN = 16000
_MAX_INPUT = 160  # Keep the existing disclosure limit, including excerpt markers.


def _permitted(text):
    import chat_nuance
    import tang_trio
    normalized = unicodedata.normalize('NFKC', text)
    if len(normalized) > _MAX_TURN * 2 or not normalized.isprintable():
        return False
    # Recheck without spaces as well. A password, opt-out, quote or forwarded
    # marker split across bubbles must veto the WHOLE turn before excerpting.
    compact = re.sub(r'\s+', '', normalized)
    joined = re.sub(r'[\W_]+', '', compact)
    if _TURN_RETRACTED.search(joined) or _CONFIDENTIAL.search(joined) or re.search(r"[【】]|'[^']{1,512}'", normalized):
        return False
    for value in dict.fromkeys((normalized, compact, joined)):
        if (_PRIVATE.search(value) or tang_trio.SECRET.search(value)
                or chat_nuance._sensitive(value) or chat_nuance.REPORTED.search(value)):
            return False
    return True


def _screen(text):
    if not isinstance(text, str) or not 4 <= len(text) <= _MAX_TURN:
        return ''
    # Accept only ordinary paragraph separators, not arbitrary controls.
    line = re.sub(r'(?:\r?\n)+', ' ', text)
    if len(line.strip()) < 4 or not _permitted(line):
        return ''
    return line


def _sample(line):
    if len(line) <= _MAX_INPUT:
        return line
    import intent_gate
    if len(set(line.strip())) < 2:
        return ''
    sample = intent_gate.excerpt(line, _MAX_INPUT)
    return sample if len(sample) <= _MAX_INPUT and _permitted(sample) else ''


def _prepare(text):
    return _sample(_screen(text))


def eligible(text):
    return bool(_prepare(text))


_SPLIT = re.compile(
    r'(?:不知道|说不清|分不清|不确定|搞不清)[^。！？!?；;]{0,14}?(?:(?:陪我|陪着我|有人陪|和你待|跟你待|你在)[^。！？!?；;]{0,10}?还是[^。！？!?；;]{0,12}?(?:独处|自己待|一个人|安静一会|静一静)|'
    r'(?:独处|自己待|一个人|安静一会|静一静)[^。！？!?；;]{0,12}?还是[^。！？!?；;]{0,12}?(?:陪我|陪着我|有人陪|和你待|跟你待|你在))')
_SETTLED = re.compile(r'不对|其实(?:我)?想|改主意|想好了|决定|算了|那就|还是(?:请|先|让|陪)|现在|我选|先让|让我|你先|只想|还是想要你|'
                      r'陪我吧|陪着我吧|我想好了|我确定|不用|不必|别理|别问|先不要|就这样|不用了|不说了|就好|就行|还是算了')
_TORN_NOTE = '他在陪伴和独处之间犹豫，不替他选。你可以说愿意在，让他不急着决定。别先告辞，也别安排他自己待着。'


_TORN_GUIDANCE = _TORN_NOTE.replace('不替他选','不替P选定')


def _unsettled(text):
    if not isinstance(text,str) or '还是' not in text:return False
    s=re.sub(r'\s+','',text)
    match=_SPLIT.search(s)
    if match is None or _SETTLED.search(s,match.end()):return False
    if re.search(r'他|她|假如|假设|如果|开玩笑|例子|举例|故事|翻译|有人说|我不是|已经决定|你觉得|你说呢|帮我选',s):
        return False
    end=re.sub(r'[，。…！!？?~、,]*$','',s[match.end():])
    return bool(re.fullmatch(r'(?:独自|安静|静静|地|先|一个人|自己|待|待着|呆|呆着|一会儿?|一下|一阵|比较好|好|才好|呢|啊|呀|说说话|聊聊|在这儿|在这里|着){0,8}',end))


_SPACE_NOTE='他最后明确想自己待一会。尊重他刚说的选择，别追问、替他改主意或坚持陪着。'
_CHOSE_SPACE=re.compile(
    r'(?:^|[，。!！,；;…])(?:那就|我想好了|算了|我决定了|我确定了|我改主意了|想好了|我想清楚了|不对)?[，,。…]*'
    r'(?:(?:那就|就)?(?:请你|你)?(?:先)?让我(?:先)?(?:一个人|独处|自己待|静一静)|'
    r'我(?:还是|现在|只|决定)?想(?:先)?(?:一个人|独处|自己待|静一静))'
    r'(?:安静|静静|地|待着|待|呆着|呆|静一静|一会儿?|一下|一阵|一阵子|会儿|吧|了|就好|就行){0,7}'
    r'(?:[，。,！!](?:你)?(?:先)?(?:不用陪我|不必陪我|不用管我|别来陪我))?[，。…！!,~]*$')


def _space_after_choice(text):
    # The final request must stand on its own. Never select an option by
    # its ordinal position, or infer a preference from an example or quote.
    if '还是' not in text:return False
    s=re.sub(r'\s+','',text)
    m=_SPLIT.search(s)
    if not m or re.search(r'他|她|别人|假如|假设|如果|比如|开玩笑|例子|举例|故事|翻译|有人说|我不是|你觉得|你说呢|帮我选|转述|台词|假装|角色扮演',s):
        return False
    return bool(_CHOSE_SPACE.search(s,m.end()))


def payload(text):
    return {
        'model': MODEL, 'store': False, 'max_output_tokens': 512,
        'reasoning': {'effort': 'low'},
        'instructions': _INSTRUCTIONS + (' 自己还没选定可判需要澄清，别替他选择。看不出意图才用不确定。' if _unsettled(text) else ''),
        'input': text,
    }


def labels(data):
    if (data.get('status') != 'completed' or data.get('error') or data.get('incomplete_details')
            or not re.fullmatch(r'gpt-6\.2-sol(?:-\d{4}-\d\d-\d\d)?', data.get('model', ''))):
        return ()
    output = data['output']
    if any(item.get('type') not in ('message', 'reasoning') for item in output):
        return ()
    messages = [item for item in output if item['type'] == 'message']
    if len(messages) != 1 or messages[0].get('role') != 'assistant' or messages[0].get('status') != 'completed':
        return ()
    parts = messages[0]['content']
    if len(parts) != 1 or parts[0].get('type') != 'output_text':
        return ()
    raw = parts[0].get('text')
    if not isinstance(raw, str) or len(raw) > 64:
        return ()
    text = raw.strip()
    if re.fullmatch(r'[0-9]{2}(?:[0-9]{2})?', text):
        tags = [_CODES.get(text[i:i+2]) for i in range(0, len(text), 2)]
        if len(set(tags)) != len(tags):
            return ()
    else:
        # Also accept exact names from the existing closed vocabulary.
        tags = re.split(r'[\s,，、]+', text)
    if not 1 <= len(tags) <= 2 or not all(tag in TAGS and tag != '不确定' for tag in tags):
        return ()
    return tuple(dict.fromkeys(tags))


# Only the relay HTTP service owns a small, dedicated pool. No traffic at
# startup, no session-level auth, no chat client, cookies or redirect handling.
_pools = {}


async def http_pool(app):
    loop = asyncio.get_running_loop()
    if loop in _pools:
        yield
        return
    _pools[loop] = None
    try:
        yield
    finally:
        client = _pools.pop(loop)
        if client is not None:
            await client.close()


@asynccontextmanager
async def _client():
    loop = asyncio.get_running_loop()
    options = dict(timeout=aiohttp.ClientTimeout(total=_TIMEOUT), trust_env=False,
                   cookie_jar=aiohttp.DummyCookieJar(),
                   json_serialize=lambda data: json.dumps(data, ensure_ascii=False, separators=(',', ':')))
    if loop not in _pools:
        async with aiohttp.ClientSession(**options) as client:
            yield client
        return
    client = _pools[loop]
    if client is None or client.closed:
        # Wait passively for the next eligible turn. An idle tunnel may be
        # retired by the server sooner. No warming requests or POST retries.
        connector = aiohttp.TCPConnector(limit=2, keepalive_timeout=90, ttl_dns_cache=30)
        trace=aiohttp.TraceConfig()
        async def reused(*_):
            _counts['gpt_conn_reused']+=1
        async def opened(*_):
            _counts['gpt_conn_opened']+=1
        trace.on_connection_reuseconn.append(reused)
        trace.on_connection_create_end.append(opened)
        client = _pools[loop] = aiohttp.ClientSession(connector=connector, trace_configs=[trace], **options)
    yield client


async def classify(text, key):
    async with _client() as client:
        async with client.post(ENDPOINT, json=payload(text), allow_redirects=False,
                               headers={'Authorization': 'Bearer ' + key}) as resp:
            if resp.status != 200 or resp.content_type != 'application/json':
                _counts['invalid_http'] += 1
                return ()
            body = bytearray()
            async for chunk in resp.content.iter_chunked(8192):
                if len(body) + len(chunk) > _LIMIT:
                    return ()
                body.extend(chunk)
            return labels(json.loads(body))


async def hint(text):
    try:
        sample = _prepare(text)
        if not sample:
            return ''
        key = _key()
        if not key:
            return ''
        async with asyncio.timeout(_TIMEOUT):
            tags = await classify(sample, key)
        if tags:
            return '、'.join(tags)
        _counts['no_label'] += 1
    except TimeoutError:
        _counts['timeout'] += 1
    except asyncio.CancelledError:
        raise
    except Exception:
        # Never log a provider response, authentication or exception text.
        _counts['request_error'] += 1
    return ''


# Statistics count drafts, never user IDs, labels, prompts, provider bodies or keys.
_counts = dict(started=0, classified=0, guided=0, filtered=0, unused=0, discarded=0, failed=0,
               primary_guided=0, backup_guided=0, during_generation=0, conflicts=0, local_cues=0, echo_blocked=0,
               at_dispatch=0, support_early=0, support_limit=0, direct_listen=0,
               timeout=0, invalid_http=0, no_label=0, request_error=0, busy=0,
               first_wire=0, first_with_label=0, pending_at_send=0, later_check=0,
               later_filtered=0, stale_tail=0, repeated_tail=0, changed_mind=0,
               question_focus=0, mixed_focus=0, repeat_cue=0, soft_close=0,
               previous_support=0, direct_complex=0, first_with_prefix=0,
               first_with_previous=0, first_with_any=0, fresh_while_connecting=0,
               first_without_help=0, prefix_saved=0, prefix_dropped=0, continuation_detail=0,
               fresh_before_check=0, ready_before_send=0, before_recall=0, fresh_during_recall=0,
               fresh_from_overlap=0, context_veto=0,
               receipt_start=0, receipt_adopted=0, receipt_wire=0, receipt_hit=0,
               receipt_abandoned=0, receipt_rejected=0, receipt_ready=0,
               long_receipt_wire=0, long_receipt_hit=0, receipt_at_flush=0,
               gpt_conn_reused=0, gpt_conn_opened=0)
_pending = set()
_elapsed_ms = deque(maxlen=64)
_high_ms = deque(maxlen=12)
_send_ms = deque(maxlen=64)
_late_ms = deque(maxlen=64)
_long_windows = deque(maxlen=64)


def _review_seconds():
    # Spend time only on an already necessary H/L check. Leave ~0.8 s
    # for inbox merging, relay work and delivery. If recent HIGH generations
    # were quick, allow a more complete check within that same target.
    n = len(_high_ms)
    if n < 4:
        return .90
    p75 = sorted(_high_ms)[(3*n-1)//4]
    return max(.25, min(2., (4200-p75)/1000))


def stats():
    samples = sorted(_elapsed_ms)
    n = len(samples)
    def p50(q):
        return sorted(q)[(len(q)-1)//2] if q else 0
    return dict(_counts, timing_count=n, p50_ms=samples[(n-1)//2] if n else 0,
                p90_ms=samples[(9*n-1)//10] if n else 0,
                send_window_ms=p50(_send_ms), long_window_ms=p50(_long_windows), late_ms=p50(_late_ms), late_samples=len(_late_ms))


async def _timed_hint(sample):
    loop = asyncio.get_running_loop()
    start = loop.time()
    try:
        result = await hint(sample)
        if result:
            _elapsed_ms.append(round(1000 * (loop.time() - start)))
        return result
    finally:
        # Release only once the classifier (including cancellation cleanup)
        # actually exits. Done callbacks run one event loop turn later.
        _pending.discard(asyncio.current_task())


def _settled(task):
    _pending.discard(task)
    if not task.cancelled():
        task.exception()  # Detached cancellation cleanup cannot leak an exception.


_NO_ADVICE = {'倾诉', '寻求陪伴'}
_DEMAND = re.compile(r'你(?:到底|倒是|怎么还|干嘛不|为什么不).{0,12}(?:说|回答|回我)|'
                     r'(?:快点|赶紧|现在就)(?:说|回答|告诉我)|听到了没|你说话啊|你怎么不理我')
_PROTECTED = re.compile(r'''[【】「」『』“”‘’<>:：\[\]"'（）()]|https?://|'''
                        r'安全|急救|报警|医院|受伤|危险|求助|伤害|呼吸|医生|救护|救命|药物|'
                        r'救急|危険|助け|病院|(?:问|说|写|喊|回|原话|举例|比如)(?:了|过|道|的是|一句|这样)?[。！!]')
# Remove at most one complete detached postscript. Never splice words or
# manufacture a new answer. Ambiguous paraphrases stay as Hydrogen wrote them.
def _postscript(pattern):
    return re.compile(r'(?<=[。！!])\s*(?:' + pattern + r')[哦啦吧啊呀呢嘛よ。！!？?]*\s*$')


_ASSENT = _postscript(r'那?我就当你(?:答应|同意|选好)了|那就这么定了|那我就替你决定了|就当你答应了|'
                      r'那?我就当你选了(?:前者|后者|第[一二]个)')
_TAIL = _postscript(
    r'(?:你)?(?:到底怎么了|所以到底怎么了|怎么不说话了?|为什么不说话|怎么不理我|'
    r'倒是说话|能不能说清楚(?:一点)?|到底在想什么|怎么还不说|为什么还不说|还不快说|'
    r'(?:快点?|赶紧|现在就)(?:说(?:清楚|出来)?|回答我|告诉我)|别卖关子了)|'
    r'早く(?:話して|言って|教えて)|なんで黙ってるの')
_DISMISS = _postscript(
    r'(?:你)?(?:别想太多了?|有什么好难过的|这有什么好难过的|这有什么好哭的|这点小事至于吗)|'
    r'(?:那|看样子|看来|那看来)你(?:现在)?已经(?:完全|彻底)?(?:没事了|想开了|放下了)|'
    r'考えすぎだよ|気にしすぎだよ')
_ADVICE = _postscript(
    r'(?:你)?(?:应该|最好|不如|还是|赶紧|快去)(?:先|去)?(?:早点睡|睡一觉|洗个澡|散散步|休息一下|出去走走)|'
    r'去(?:睡一觉|洗个澡|散散步|休息一下|出去走走)')
_ECHO = re.compile(r'(?:本句可能的意图|可选参考标签|意图提示|可能的意图|意图标签|意图分类)\s*[:：]')
_AGREED = re.compile('约好|确定了|同意|我选|就定|决定了|我答应|就这么办|我愿意|就这么定|賛成|決めた')


def _agreed(text):
    # The last explicit mention wins. A question or denial isn't assent.
    confirmed = False
    for match in _AGREED.finditer(text):
        before = re.split(r'[。，,！？?!；;]|但是?|不过|可是', text[max(0,match.start()-12):match.start()])[-1]
        after = re.split(r'[。，,！!；;]', text[match.end():match.end()+12])[0]
        confirmed = not (re.search(r'没|不是|不同|不算|不$|并非|还未|从未|哪有|何时|什么时候|有没有|如果|要是|假如|'
                                   r'是否|会不会|凭什么|哪(?:里|时)|谁说|以为|别替|别把|当(?:作|成)?我|不代表', before)
                         or re.search(r'[?？]', after)
                         or re.match(r'(?:了|过|的|呀|呢|啊|吗|嘛|么|吧){0,3}(?:[?？]|吗|么|什么|哪|还是|しない|のか)', after))
    return confirmed


_STOCK = _postscript(
    r'(?:(?:你)?(?:接着|继续|慢慢|往下|接着往下|想说就接着)(?:说|讲)(?:吧|啊|呀|就好)?[，、, ]*)?'
    r'我(?:在听着|在听|听着|在这儿听着|一直在听|在这听着)|你(?:接着|继续|慢慢)(?:讲|说)(?:下去)?')
_OPENING = re.compile(
    r'^(?:嗯[，, ]*)?(?:我(?:在听着|在听|听着|在这儿听着|一直在听)(?:呢|啊|呀)?|你(?:继续|接着|慢慢)(?:说|讲)(?:吧|啊)?)[。！!]\s*')
_CERTAINTY = _postscript(
    r'(?:我知道)?你(?:就是|肯定是|明明就是|其实就是)(?:在)?(?:装没事|逞强|嘴硬|强颜欢笑)|'
    r'(?:你)?别(?:再)?(?:装了|硬撑了|逞强了)|你就是不肯承认')
_RUSH = _postscript(
    r'(?:你)?(?:赶紧|快|快点)(?:给我)?(?:讲下去|接着说|说下去|说清楚)|'
    r'所以你到底想让我怎么做|你就不能直接说吗|你倒是接着说|你就别纠结了|没什么大不了的')
_WITHDRAWN = _postscript(r'我就不回答了|那我就不说了|我就当你没问过了|那我就当你不需要答案了')
_CONTINUE = re.compile(r'^(?:那|嗯|还有|对了|其实)?(?:我还没(?:讲|说)完|我接着(?:讲|说)|接着上面|刚才那件事|这件事我还想说|'
                       r'我再说一点|刚刚那件事|说到这里|さっきの続き|まだ話の続き)')
_SOFT_CLOSE = re.compile(r'^(?:哈{2,6}|嗯+|算了|唉)?(?:我)?(?:没事|没关系|没什么|无所谓|都行|也还好)(?:了|啦|啊|的|呀|吧|哦){0,3}'
                         r'(?:(?:反正|我|也|一直|早就|早|都|已经|就|本来|还|又|不就|能|能有|没|有|什么|那样){0,9}(?:习惯了|这样了|没事|这样|习惯|办法|关系|事))?$')
_QUIT = re.compile(r'翻篇|到此为止|不说了|别问|换个?话题|先不聊|先这样|不用回|不要回|不必回复|'
                   r'不需要|不想说|现在好了|真的没事|真没事|好多了|不用担心|已经没事|先忙|晚安|不再想|说别的|别再说|打住|没事了')
_OTHER = re.compile(r'他(?:说|问)|她(?:说|问)|转述|朋友说|原话|举例|如果|假如|比如|小说|剧本|歌词|台词|开玩笑|不是我|我并不|搞错|换个|别再提|这事过去|玩笑而已')
_NO_TRIM = re.compile(r'如果|要是|比如|例如|除非|假如|要不|不是说|也许|别说|原话|说过|照着|复述|照念|开口|这句|那句|最后一句|只有|除外|不要删|不要省|想听|听你说|你说你|说给我听|听我说话吗|在听吗|有没有在听|你听到了吗')
_SOFT_NOTE = '接住这一声就停。别重提刚才的事，不替他断定释怀或逞强，不试探、不催问。'
_CONTINUE_NOTE = '他在续讲刚才那件事。只回应这次新说的那一处，别从头再安慰一遍。'
_REPEAT_NOTE = '上次已经表示在听了。这次说你的具体感受就好，别再邀他继续讲。'


# A client can withdraw a draft while Hydrogen is writing and extend the
# same message. Keep only an anonymous, positive support decision: no text,
# class list, future, generation or unconfirmed assistant response.
_PREFIX_NOTE = '前几条是在倾诉。按这次补充接住具体的事和感受，别催他说，也别替他推断原因。'
_FOLLOW_NOTE = '他在续讲这件事。关注新说的感受，别重复安慰或催他说。'
_CHANGED = re.compile(
    r'改主意|刚才说错|其实不是|我说错|我弄错|我记错|更正|开玩笑|逗你|闹着玩|不是我|'
    r'完全不是|说反了|不是这个意思|不是这个事|不对|说错了|不需要|不用你|我没觉得|撤回|作废|'
    r'另外|另一件|还有一件|再说一个|换个|换话题|别的事|其他事|其他话题|先不说|先到这|说完了|讲完了|'
    r'不想再说|先不讲|先不谈|不讲了|不想讲|不想聊|别再聊|先别说|不聊了|让我一个人|想独处|想自己待|算了|跟刚才无关|先别|别管|我很好|不难过|没那么难|没觉得|已经好了|不想听|没关系了|'
    r'说点别的|不要再|误会了|别提|收回|さっきのは|別の話|話を変|もう平気|冗談|違う話|訂正')
_TOPIC = re.compile(r'^(?:我)?(?:刚(?:刚|才)(?:说的|提到的|讲的)?(?:那|这)(?:件事|个事|个时候|一段)|'
                    r'刚(?:才|刚)(?:漏说|还没说|没讲|没说|忘了说|还有一点)|还有一点我没(?:说|讲)|再说回刚才|接着刚才|'
                    r'说回那件事|关于刚才|刚才说到的|我再补充一点|さっき話した|先ほどの続き)')
_ADDED = re.compile(r'^(?:而且|还有|其实|当时|那时|后来|然后|我当时|我后来|我还是|可是|可我|但是|但我|最让我|最难受|最委屈|'
                   r'那一刻|我最|那会儿|我还|我才|我就|我一直|我真的|就是|刚才|接着|还有就是|我只是|我只想|我就想|'
                   r'你先听|先听|只想|就想|听我说|それで|あの時|その時|そのあと|でも)')
_ORDER = re.compile(r'请你|帮我|你帮忙|能不能|替我|直接说|给我一句|想个办法|我想问|我有个问题|回答我|你说呢|你觉得|你的看法|分析一下|'
                   r'讲讲你|想听你|告诉我|为什么|该不该|怎么办|做什么|换成你|如果是你|给我发|表情包|スタンプ|教えて|どう思う')
_NEGATIVE = re.compile(r'没(?:有|那么|再|怎么)?(?:觉得|感到)?(?:难过|委屈|难受|想哭|失落)|不(?:觉得|太|会|再|怎么)?(?:委屈|难受|想哭|失落)|'
                       r'其实我很开心|不难受|都是编的|编故事|我在演|随便说说|不是在倾诉|只是举例|算我没说|本当は違う')
_THIRD_PARTY = re.compile(r'(?:他|她|别人|有人|室友|朋友|家人|同事|同学|搭档)[^我]{0,24}(?:难受|难过|伤心|委屈|痛苦|想哭|哭了|失落|后悔|焦虑|不安|落泪)')
_CACHE_SECONDS = 14.0


def _same_feeling(reading):
    if (reading.phrase or reading.reference or reading.tense or reading.ambiguous
            or reading.preference=='advice' or reading.live_questions or reading.held_back
            or reading.torn or not (reading.strong or reading.pain)):
        return False
    if reading.question and not reading.explicit_listen:
        return False
    return not any(r.search(reading.words) for r in (_OTHER,_QUIT,_CHANGED,_NEGATIVE))


def _topic_link(text, previous):
    if _TOPIC.search(text):
        return True
    if not _ADDED.search(text):
        return False
    # Require a concrete repeated fragment as well as an opening connective.
    clean=re.sub(r'我|你|他|她|也|很|自己|明明|还是|刚才|当时|后来|想哭|难受|难过|委屈|开心|高兴|不起来|其实|失落|觉得|真|一点|有点|就是|那时候|今天|一直|因为|只是|没有|那个|喜欢|一直|不想|好像|一件事|这件事',' ',text[:168])
    for part in clean.split():
        for i in range(len(part)-4):
            snippet=part[i:i+5]
            if len(set(snippet))>=4 and snippet in previous:
                return True
    return False


class _Flight:
    __slots__=('at','transport','size','fingerprint','supported','disconnected','ended')
    def __init__(self,transport):
        self.at=time.monotonic()
        self.transport=None
        if transport is not None:
            try:self.transport=weakref.ref(transport)
            except TypeError:pass
        self.size=self.fingerprint=0
        self.supported=self.disconnected=self.ended=False

    def closed(self):
        if self.ended:
            return self.disconnected
        t=self.transport() if self.transport else None
        return t is not None and t.is_closing() is True


def open_flight(app,request):
    """Only called at the private handler after validating the request."""
    last=getattr(app,'_qq_flight',None)
    ticket=_Flight(getattr(request,'transport',None))
    app._qq_flight=ticket
    return ticket,last if isinstance(last,_Flight) else None


def close_flight(flight,request,completed):
    ticket,_=flight
    transport=getattr(request,'transport',None)
    ticket.disconnected=not completed and (transport is None or transport.is_closing() is True)
    ticket.ended=True
    ticket.transport=None
    # A completed or failed draft is never treated as an interrupted burst.
    if not ticket.disconnected:
        ticket.size=ticket.fingerprint=0
        ticket.supported=False


def _trusted_part(assist,tags):
    r=assist.reading
    from intent_gate import _NOT_OWN
    return bool(tags & _NO_ADVICE and tags<=_NO_ADVICE|{'分享','回忆','试探'} and _same_feeling(r)
                and not (_THIRD_PARTY.search(r.words) or _NOT_OWN.search(r.words)))


def bind_flight(assist,flight,text,prior,recent_count,frame):
    """Only an approved complete new input can refer to an interrupted prefix."""
    if (flight is None or assist is None or frame.route not in ('daily','distress','followup')
            or frame.stop or frame.tease or frame.returning or frame.feeling in ('identity','stop','clarify','crisis')
            or not isinstance(recent_count,int) or recent_count<0 or len(prior)>12
            or text!=assist.reading.text or not _same_feeling(assist.reading)):
        return
    from memory import private_turn
    # prepare already screened this exact immutable string, before sampling.
    # A different object must pass the full test in its own right.
    if private_turn(text) or (assist._screened is not text and not _screen(text)):return
    history=hash(tuple((m.get('role'),m.get('content')) for m in prior))
    ticket,last=flight
    ticket.size=len(text)
    ticket.fingerprint=hash((text,history))
    assist.flight=ticket
    # The result may have arrived during local retrieval, before this
    # verified history was available. Capture it once, after validation.
    if assist.task is not None and assist.task.done():
        assist._capture_part()
    if last is None or last.size<4 or not 0<=ticket.at-last.at<=_CACHE_SECONDS:
        return
    n=last.size
    if len(text)<=n+1 or text[n]!='\n' or hash((text[:n],history))!=last.fingerprint:
        return
    from intent_gate import clean
    extra=text[n+1:].strip()
    if not extra or len(extra)>2400 or extra.count('\n')>2:return
    words=clean(extra)
    # A past uncertainty in a story, followed by "listen first", is not
    # a current advice request. Keep direct questions and tasks excluded.
    orders=words
    if assist.reading.explicit_listen:
        orders=re.sub(r'((?:当时|那时|那会儿|那一刻|以前)[^你]{0,24}?不知道)该不该',r'\1',words)
    if (len(words)<4 or re.search(r'[?？]',extra) or _ORDER.search(orders)
            or not _ADDED.search(words) or any(v.search(words) for v in (_OTHER,_QUIT,_CHANGED,_NEGATIVE))):
        return
    from intent_gate import _PAIN, _EXPLICIT_HEAR, _NOT_OWN
    if _NOT_OWN.search(words) or _THIRD_PARTY.search(words):return
    # Verify every appended part as well as the entire combined turn.
    # An unrelated middle line cannot inherit the rest of the burst's intent.
    first=clean(text[:n])
    for line in extra.split('\n'):
        part=clean(line)
        if len(part)<4 or not _ADDED.search(part):return
        if not (_PAIN.search(part) or _EXPLICIT_HEAR.search(part) or _topic_link(part,first)):return
        if len(line)>600 and not (_EXPLICIT_HEAR.search(part[-180:]) or _topic_link(part,first)):return
    assist.preceding=last


def _recent_pair(prior, recent_count):
    # Only contiguous, confirmed, filtered turns from this private session.
    if not isinstance(recent_count,int) or recent_count<2 or not prior:
        return ()
    chunks=[]
    for row in reversed(prior[-min(recent_count,12):]):
        value=row.get('content')
        if not isinstance(value,str) or not value or len(value)>16000:
            return ()
        if row.get('role')=='user':
            return (value,'\n'.join(reversed(chunks))) if chunks else ()
        if row.get('role')!='assistant' or len(value)>1800:
            return ()
        chunks.append(value)
    return ()


def _match(user, answer):
    # The installed bubble style removes a final full stop on each line.
    # Keep all words and question marks. Never store an excerpt or a label.
    return hash((user.strip(),re.sub(r'[\s。]+','',answer)))


def _stock(answer):
    return bool(_STOCK.search('。'+answer.strip().rstrip('。')+'。')
                or re.search(r'(?:^|[，。\n])我(?:在听着|在听|听着|一直在听)(?:呢|啊|呀)?[。！…~]*$',answer.strip()))


def turn_note(app, text, prior, recent_count, assist, frame):
    """Consume an anonymous one-turn marker only after the matching QQ receipt."""
    marker=getattr(app,'_qq_support_once',None)
    if marker is not None:app._qq_support_once=None
    if (frame.route not in ('daily','distress','followup') or frame.feeling in ('identity','stop','clarify','crisis')
            or frame.stop or frame.tease or frame.returning):
        return ''
    if not prior or not recent_count or recent_count<2:return ''
    if assist is None and len(text)>64:return ''
    from intent_gate import clean, _PAIN, _MASK, _HESITATE, _DOUBT, _COVER
    words=clean(text)
    if not words or _QUIT.search(words) or _OTHER.search(words):return ''
    if assist is None and (len(words)>28 or not _SOFT_CLOSE.fullmatch(words)):return ''
    pair=_recent_pair(prior,recent_count)
    if not pair:return ''
    last,reply=pair
    if len(reply)>3000 or len(last)>16000:return ''
    if not _screen(last):return ''
    if assist is None:
        # An acknowledgement alone never triggers a request or implies distress.
        if not _permitted(text.strip()):
            return ''
        from memory import private_turn
        if private_turn(last):
            return ''
        from chat_emotion import ends
        earlier=clean(last)
        if not ends(earlier) and any(rx.search(earlier) for rx in (_PAIN,_MASK,_HESITATE,_DOUBT,_COVER)):
            _counts['soft_close']+=1
            return _SOFT_NOTE
        return ''
    r=assist.reading
    if r.phrase or r.reference or r.tense or r.preference=='advice' or r.live_questions:
        return ''
    if not (r.strong or r.pain or r.preference=='listen'):
        return ''
    notes=[]
    if _stock(reply):
        assist.repeated=True
        notes.append(_REPEAT_NOTE)
        _counts['repeat_cue']+=1
    if (marker and 0<=time.monotonic()-marker[0]<=180 and not r.ambiguous
            and marker[1]==_match(last,reply) and not (_CHANGED.search(words) or _NEGATIVE.search(words)
            or _ORDER.search(words) or _THIRD_PARTY.search(words))):
        direct=_CONTINUE.search(words)
        if direct or (_same_feeling(r) and _topic_link(words,clean(last))):
            assist.previous_note=_CONTINUE_NOTE if direct else _FOLLOW_NOTE
            notes.append(assist.previous_note)
            _counts['previous_support']+=1
            if not direct:_counts['continuation_detail']+=1
    return ''.join(notes)


def remember_support(app, assist, user, answer):
    # A draft by itself proves nothing. The next turn must match BOTH sides
    # from the local QQ receipt history before this marker can have any effect.
    if assist.confirmed_support and answer and len(answer)<=1800:
        app._qq_support_once=(time.monotonic(),_match(user,answer))


class Parallel:
    """One cancellable task per authenticated draft. Only inspect finished results."""
    def __init__(self, reading, sample):
        self.text = re.sub(r'\s+', '', reading.text)
        self.sample = sample
        self.reading = reading
        self._screened=self._receipt_sample=None
        self.space_requested=_space_after_choice(reading.text)
        self.task = None
        self.guidance = ''
        self.filtered = self.conflict = self.local_sent = self.local_high = False
        self.attempts = 0
        self.support_confirmed = False
        self.confirmed_support = self.repeated = False
        self.sent_at = self.tag_at = self.started_at = None
        self.flight=self.preceding=None
        self.previous_note=''
        self.ready_on_return=False
        self.by_receipt=self.adopted=self.receipt_ready=False
        self.prefix_sent=self.previous_sent=self.dispatch_label=False

    def __enter__(self):
        self.started_at = time.monotonic()
        self.task = asyncio.create_task(_timed_hint(self.sample), name='private-intent')
        self.task.add_done_callback(self._arrived)
        _pending.add(self.task)
        self.task.add_done_callback(_settled)
        _counts['started'] += 1
        return self

    def _arrived(self, task):
        if (not task.cancelled() and self.tag_at is None
                and not (isinstance(task,asyncio.Task) and task.cancelling())):
            self.tag_at=time.monotonic()
            self._capture_part()

    def _capture_part(self):
        part=self.flight
        if (part is not None and not part.supported and (not part.ended or part.disconnected)
                and _trusted_part(self,set(self._usable()))):
            part.supported=True
            _counts['prefix_saved']+=1

    def _attach_part(self):
        last=self.preceding
        if (not last or self.attempts!=1 or self.guidance or self.conflict or self.previous_note
                or not 0<=time.monotonic()-last.at<=_CACHE_SECONDS or not last.closed()):
            return False
        return last.supported

    def sending(self):
        # Count the first attempted primary send, not mere prompt assembly,
        # socket opens, the judgement, or a successful backup.
        if self.attempts!=1 or self.sent_at is not None or self.started_at is None:
            return
        self.sent_at=time.monotonic()
        _send_ms.append(max(0,round((self.sent_at-self.started_at)*1000)))
        _counts['first_wire']+=1
        if self.by_receipt and self.adopted:
            _counts['receipt_wire']+=1
            if self.guidance:_counts['receipt_hit']+=1
            if len(self.reading.text)>=180:
                _counts['long_receipt_wire']+=1
                if self.guidance:_counts['long_receipt_hit']+=1
                _long_windows.append(max(0,round((self.sent_at-self.started_at)*1000)))
        if self.guidance:
            _counts['first_with_label']+=1
            if self.ready_on_return:_counts['fresh_from_overlap']+=1
            if self.dispatch_label:_counts['fresh_while_connecting']+=1
            else:_counts['ready_before_send']+=1
        elif not self.task.done():_counts['pending_at_send']+=1
        if self.prefix_sent:_counts['first_with_prefix']+=1
        if self.previous_sent:_counts['first_with_previous']+=1
        field='first_with_any' if self.guidance or self.prefix_sent or self.previous_sent else 'first_without_help'
        _counts[field]+=1

    def _peek(self):
        if not self.task.done() or self.task.cancelled():
            return ''
        try:
            return self.task.result()
        except Exception:
            return ''

    def _usable(self):
        result = self._peek()
        if not result:
            return ()
        tags = tuple(result.split('、'))
        if (len(tags) > 2 or any(tag not in TAGS or tag == '不确定' for tag in tags)
                or (self.space_requested and not set(tags)<={'改口','拒绝','告别'})
                or not self.reading.accepts(set(tags))):
            self.conflict = True
            return ()
        return tags

    def record_high(self, seconds):
        _high_ms.append(round(seconds * 1000))

    def support_turn(self):
        r = self.reading
        # Torn choices pass plan() only for personal or emotional wording.
        return not r.reference and (r.strong or r.torn)

    def clear_listening_request(self):
        # Require a current explicit ending as well as the existing interpretation.
        # A remembered preference, quotation, question or change of mind is insufficient.
        from intent_gate import _EXPLICIT_HEAR
        r = self.reading
        if (r.reference or r.ambiguous or r.tense or r.held_back or not r.strong
                or not (r.pain or r.absent) or r.preference != 'listen'
                or not _EXPLICIT_HEAR.search(r.words[-180:])):
            return False
        self.local_high = True
        _counts['direct_listen'] += 1
        return True

    def _confirms_support(self, tags):
        # Agreement with the current wording may only raise effort. A bare
        # question, probe or label on its own is never evidence of distress.
        if not tags:
            return False
        r = self.reading
        if r.preference == 'advice':
            return '询问' in tags and tags <= {'询问', '倾诉', '改口'}
        if (r.torn and '需要澄清' in tags and tags <= _NO_ADVICE | {'试探','需要澄清'}
                and not r.preference and not r.tense and _unsettled(r.text)):
            return True
        if (r.held_back or r.torn) and tags <= {'试探', '需要澄清'}:
            return True
        return bool(tags & _NO_ADVICE and tags <= _NO_ADVICE | {'试探', '改口'})

    def clear_complex(self):
        r=self.reading
        if self.space_requested and r.torn and not (r.reference or r.tense or r.phrase or r.live_questions):
            self.local_high=True
            _counts['direct_complex']+=1
            return True
        if (r.phrase or r.reference or r.tense or r.ambiguous or r.held_back
                or not (r.cover or (r.live_questions and r.mixed and r.pain))):
            return False
        self.local_high=True
        _counts['direct_complex']+=1
        return True

    async def review(self, check):
        """Shorten only a running H/L check. GPT itself is never awaited."""
        loop = asyncio.get_running_loop()
        regular = _review_seconds()
        r = self.reading
        # Hesitating to open up without a clear feeling deserves more of
        # the existing semantic check. This is still shorter than its 2.8 s
        # ceiling. Never hold a finished check open for a pending label.
        uncertain = (r.held_back or r.torn) and not (r.absent or r.mixed or r.pain or r.preference)
        seconds = 2.0 if uncertain and regular >= .5 else regular
        started = loop.time()
        budget = asyncio.timeout_at(started + seconds)
        active, early = True, False
        if self.task.done() and self._confirms_support(set(self._usable())):
            import inspect
            if inspect.iscoroutine(check) and inspect.getcoroutinestate(check)==inspect.CORO_CREATED:
                # Don't start a redundant intensity request just to cancel it.
                # Never close an already running judgement.
                check.close()
                self.support_confirmed=True
                _counts['fresh_before_check']+=1
                _counts['support_early']+=1
                return 'H'

        def arrived(_):
            nonlocal early
            # A done callback can already be queued when the check ends.
            if not active or budget.expired():
                return
            tags = set(self._usable())
            if self._confirms_support(tags):
                early = True
                budget.reschedule(loop.time())
            elif not tags and seconds > regular:
                budget.reschedule(started + regular)

        try:
            async with budget:
                self.task.add_done_callback(arrived)
                try:
                    label = await check
                finally:
                    active = False
                    self.task.remove_done_callback(arrived)
        except TimeoutError:
            if not budget.expired():
                raise  # Independent provider failure, not our local deadline.
            label = None
        if early:
            self.support_confirmed = True
            _counts['support_early'] += 1
            return 'H'
        if budget.expired():
            _counts['support_limit'] += 1
            self.local_high = True
            return None  # Local HIGH, not a successful remote judgement.
        return label

    def for_prompt(self, *, dispatch=False):
        # A second look at send time is still the same generation attempt.
        if not dispatch:
            self.attempts += 1
        if self.guidance:
            return ''
        tags = self._usable()
        if not dispatch and self.attempts==1 and (tags or self.local_high or not self.task.done()):
            r=self.reading
            if r.focus_note and r.live_questions:_counts['question_focus']+=1
            if r.focus_note and r.cover:_counts['mixed_focus']+=1
        r=self.reading
        split=(r.torn and not (r.preference or r.reference or r.tense or r.held_back)
               and _unsettled(r.text))
        if tags:
            rule = ('' if self.local_sent else _SPACE_NOTE if self.space_requested else
                    _TORN_GUIDANCE if split else self.reading.direction(set(tags)))
            self.guidance = '\n本句可能的意图：' + '、'.join(tags) + '。以P的原话和最后要求为准，不复述标签。' + rule
            _counts['primary_guided' if self.attempts == 1 else 'backup_guided'] += 1
            if dispatch:
                _counts['at_dispatch'] += 1
                self.dispatch_label=True
            return self.guidance
        if not self.local_sent and self.space_requested:
            self.local_sent=True
            _counts['local_cues']+=1
            return '\n'+_SPACE_NOTE
        if not self.local_sent and split and (self.local_high or not self.conflict):
            self.local_sent=True
            _counts['local_cues']+=1
            return '\n'+_TORN_NOTE
        if not self.local_sent and (self.local_high or not self.task.done()):
            r = self.reading
            local = r.local
            if self.local_high and not (local or r.preference or r.tense or r.question):
                if r.absent:
                    local = '留意他提到的日常动作和落差，不猜谁离开了或是什么原因。'
                elif r.torn:
                    local = '留意他还在犹豫，给他余地，不替他选。'
                elif r.mixed:
                    local = '让事情的结果和当下的感受都成立，不替他宣布释怀。'
            if local:
                self.local_sent = True
                _counts['local_cues'] += 1
                return '\n' + local
        return ''

    def annotate(self, system, *, dispatch=False):
        # Reuse a note first added at dispatch if a transport fails. The
        # fallback may share either the original or an already annotated prompt.
        note = self.for_prompt(dispatch=dispatch) or self.guidance
        if self.preceding is not None:
            # Keep the origin distinct. A fresh accepted tag always wins.
            if self.prefix_sent:
                system=system.replace('\n'+_PREFIX_NOTE,'',1)
                self.prefix_sent=False
            if self._attach_part():
                self.prefix_sent=True
                system+='\n'+_PREFIX_NOTE
            elif self.conflict and self.preceding.supported:
                _counts['prefix_dropped']+=1
                self.preceding=None
        if self.previous_note:
            self.previous_sent=self.previous_note in system
        return system + note if note and not system.endswith(note) else system

    def dialogue(self, raw):
        # Only strip an exact copy of our own annotation, or an isolated line
        # with the same accepted tags. Reject other internal metadata before
        # the normal sticker and dialogue validator. Never retry for this.
        if self.guidance and self.guidance.strip() in raw:
            raw=raw.replace(self.guidance.strip(),'').strip()
            _counts['echo_blocked']+=1
            if not raw:raise ValueError('invalid private metadata')
        if _SPACE_NOTE in raw:
            raw=raw.replace(_SPACE_NOTE,'').strip()
            _counts['echo_blocked']+=1
            if not raw:raise ValueError('invalid private metadata')
        if _TORN_NOTE in raw or _TORN_GUIDANCE in raw:
            raw=raw.replace(_TORN_NOTE,'').replace(_TORN_GUIDANCE,'').strip()
            _counts['echo_blocked']+=1
            if not raw:raise ValueError('invalid private metadata')
        if _PREFIX_NOTE in raw or _FOLLOW_NOTE in raw or _CONTINUE_NOTE in raw:
            _counts['echo_blocked']+=1
            raw=raw.replace(_PREFIX_NOTE,'').replace(_FOLLOW_NOTE,'').replace(_CONTINUE_NOTE,'').strip()
            if not raw:raise ValueError('invalid private metadata')
        if not _ECHO.search(raw):
            return raw
        _counts['echo_blocked'] += 1
        if self.guidance:
            raw = raw.replace(self.guidance.strip(), '').strip()
            marker = self.guidance.strip().split('。', 1)[0]
            raw = re.sub(r'(?m)^[ \t]*'+re.escape(marker)+r'[。 \t]*\r?$', '', raw).strip()
        if not raw or _ECHO.search(raw):
            raise ValueError('invalid private metadata')
        return raw

    def finish(self, answer, reaction):
        tags = set(self._usable())
        if not tags:
            return answer
        if not self.guidance:
            _counts['during_generation'] += 1
            _counts['later_check'] += 1
            if self.sent_at is not None:
                elapsed=(self.tag_at or time.monotonic())-self.sent_at
                if elapsed>0:_late_ms.append(round(1000*elapsed))
        local=self.reading
        self.confirmed_support=bool(tags & _NO_ADVICE and tags<=_NO_ADVICE|{'分享','回忆','试探'}
            and not (local.phrase or local.reference or local.ambiguous or local.tense or local.live_questions)
            and local.preference!='advice' and (local.strong or local.pain))
        if len(answer)>480:
            return answer
        protected=_PROTECTED.search(answer)
        if protected:
            # '说。' may belong to the detached invitation itself. A quote,
            # warning or any other match in the lead still protects the whole text.
            tail=_STOCK.search(answer) if self.repeated else None
            if not (tail and protected.start()>=tail.start() and protected[0] in ('说。','说！','说!')):
                return answer
        rules = []
        unresolved = ('需要澄清' in tags or (local.ambiguous and '试探' in tags)
                      or (local.reference and tags & {'询问','追问','试探'}))
        if unresolved and not _agreed(self.text):
            rules.append(_ASSENT)
        if (tags & _NO_ADVICE and not tags & {'询问','追问','需要澄清'}
                and local.preference != 'advice' and (local.preference == 'listen' or not local.question)):
            if reaction is not None and reaction.get('tag') and not reaction.get('only'):
                import ame_stickers
                if not ame_stickers.REQUEST.search(self.text):
                    reaction.update(tag='', only=False)
                    self.filtered = True
            rules.append(_TAIL)
            if local.strong:
                rules.append(_DISMISS)
            if local.preference == 'listen':
                rules.append(_ADVICE)
        # Only detached, unambiguous postscripts. A useful question, wording
        # request, warning, quote or a substantive answer is never rewritten.
        context=self.text
        if local.live_questions and tags & {'询问','追问'}:
            context=re.sub(r'如果是你|怎么开口', '', context)
        if not (local.phrase or _NO_TRIM.search(answer) or _NO_TRIM.search(context)):
            if self.confirmed_support and (not local.question or local.preference=='listen'):
                rules.extend((_CERTAINTY,_RUSH))
                if self.repeated and not local.held_back:
                    rules.append(_STOCK)
                    opening=_OPENING.match(answer)
                    if opening:
                        rest=answer[opening.end():].strip()
                        if (len(re.sub(r'\W','',rest))>=10 and not _stock(rest)
                                and not (_PROTECTED.search(self.text) or _DEMAND.search(rest)
                                         or re.search(r'[?？]|^(?:但|可我|不过|所以|然而|可是|才|因为|然后|没听)',rest))):
                            self.filtered=True
                            _counts['repeated_tail']+=1
                            return rest
            if (local.live_questions and tags & {'询问','追问'} and not local.tense
                    and local.preference!='listen' and not _OTHER.search(context)):
                rules.append(_WITHDRAWN)
        for rule in rules:
            match = rule.search(answer)
            if match:
                lead = answer[:match.start()].rstrip()
                if rule in (_STOCK,_CERTAINTY,_RUSH,_WITHDRAWN):
                    if (len(re.sub(r'\W','',lead))<10 or re.search(r'[?？]|意思是|只想说|其实就是|我想说|真实想法|^我也不知道[，。]',lead)
                            or _stock(lead) or _PROTECTED.search(self.text)):
                        continue
                    if rule is _WITHDRAWN and not re.search('我觉得|我认为|换成我|我会|我选|我的看法|我愿意|我不愿意|我想先',lead):
                        continue
                if len(lead) >= 5 and not _DEMAND.search(lead):
                    if rule is _STOCK:_counts['repeated_tail']+=1
                    if rule in (_CERTAINTY,_RUSH):_counts['stale_tail']+=1
                    if rule is _WITHDRAWN:_counts['changed_mind']+=1
                    self.filtered = True
                    return lead
        return answer

    def __exit__(self, exc_type, *_):
        if self.by_receipt and not self.adopted:_counts['receipt_abandoned']+=1
        if self.flight is not None and self.task.done():
            self._capture_part()
        if not self.task.done():
            self.task.cancel()
            _counts['discarded'] += 1
        elif self._peek():
            _counts['classified'] += 1
            if self.guidance:
                _counts['guided'] += 1
            if self.filtered:
                _counts['filtered'] += 1
                if not self.guidance:_counts['later_filtered']+=1
            if self.conflict:
                _counts['conflicts'] += 1
            if not self.guidance and not self.filtered:
                _counts['unused'] += 1
        else:
            _counts['failed'] += 1


def chat_json(data):
    """Use UTF-8 on the QQ Hydrogen wire. Keep all characters and JSON types."""
    if not isinstance(data, dict) or ('systemInstruction' not in data and data.get('model') != 'gemini-4-hydrogen'):
        return json.dumps(data)
    text = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
    # Preserve the previous serializer's behavior on malformed surrogate input.
    return json.dumps(data) if re.search(r'[\ud800-\udfff]', text) else text


class _DraftJSON(aiohttp.payload.JsonPayload):
    """One request only. The serialized original is ready if GPT is late."""
    def __init__(self, data, intent, native):
        super().__init__(data, dumps=chat_json)
        self.data, self.intent, self.native = data, intent, native

    def ready_body(self):
        if not self.intent.task.done() and self.intent.preceding is None:
            return None
        # The system part is the only writable position. Do not modify the
        # caller's payload, which may be shared with the backup connection.
        if self.native:
            instruction = self.data['systemInstruction']
            first, *rest = instruction['parts']
            updated = self.intent.annotate(first['text'], dispatch=True)
            if updated != first['text']:
                parts = [dict(first, text=updated), *rest]
                return dict(self.data, systemInstruction=dict(instruction, parts=parts))
        else:
            first, *rest = self.data['messages']
            updated = self.intent.annotate(first['content'], dispatch=True)
            if updated != first['content']:
                return dict(self.data, messages=[dict(first, content=updated), *rest])
        return None


class ChatRequest(aiohttp.ClientRequest):
    async def send(self, conn):
        # aiohttp has acquired the connection, but hasn't sent any headers.
        # Never wait for a classifier or rewrite an in-flight request.
        if isinstance(self.body, _DraftJSON):
            draft = self.body.intent
            # A ready response can be queued behind the connection callback.
            # Let runnable work finish without holding the socket on a timer.
            flush=False
            if (draft.started_at is not None and not draft.task.done()
                    and time.monotonic()-draft.started_at>=.012):
                await asyncio.sleep(0)
                if draft.by_receipt and draft.adopted and not draft.task.done():
                    # A readable socket schedules its reader, which in turn
                    # wakes the task parsing GPT's complete response. Give
                    # those queued callbacks one turn, never a timed wait.
                    flush=True
                    await asyncio.sleep(0)
            updated = self.body.ready_body()
            if updated is not None:
                await self.update_body(aiohttp.payload.JsonPayload(updated, dumps=chat_json))
            if flush and draft.attempts==1 and draft.sent_at is None and draft.dispatch_label:
                _counts['receipt_at_flush']+=1
            draft.sending()
        return await super().send(conn)


def request_body(data, intent, *, native):
    if isinstance(intent, Parallel):
        return {'data': _DraftJSON(data, intent, native)}
    return {'json': data}


def _screened_draft(text, line, reading):
    # line is the result of screening the entire original, including all
    # bubbles. The shortened sample has a second, independent privacy check.
    sample = _sample(line)
    if sample:
        draft=Parallel(reading,sample)
        draft._screened=text
        return draft


def prepare(cfg, text, frame, detail, *, early=False):
    """CPU only, safe inside the existing merge window. No credentials or I/O."""
    try:
        import intent_gate
        if not configured(cfg):
            return None
        if early:
            if not isinstance(text,str) or not 10<=len(text)<=_MAX_TURN:return None
            reading=intent_gate.Reading(text,detail)
            if not (reading.strong or reading.torn):return None
        line = _screen(text)
        if not line:
            return None
        if not early:
            reading = intent_gate.Reading(text, detail)
        if not reading.needed(frame.route, frame.feeling):
            return None
        return _screened_draft(text,line,reading)
    except Exception:
        pass
    return None


def activate(cfg, draft):
    if draft is None:return None
    if len(_pending)>=2:
        # A task cancelled before it started never ran its finally block.
        for job in tuple(_pending):
            if isinstance(job,asyncio.Future) and job.done():_pending.discard(job)
    if len(_pending)>=2:
        _counts['busy']+=1
        return None
    try:
        if enabled(cfg):return draft
    except Exception:
        pass
    return None


def receipt_candidate(cfg,text):
    """Current text only. No retrieval, prior message, state write or external handle."""
    try:
        from memory import private_turn
        import chat_nuance, intent_gate
        if not configured(cfg):return
        r=intent_gate.receipt_reading(text)
        if (r is None or private_turn(text) or chat_nuance.ACK.fullmatch(r.words)
                or chat_nuance._ANSWER.fullmatch(r.words)):
            return
        # Only unambiguous current text can be used before final context.
        if chat_nuance.listen(text,(),distress=False) in (chat_nuance._LIGHT,chat_nuance._REPAIR):
            return
        line=_screen(text)
        if not line:return
        draft=_screened_draft(text,line,r)
        if draft is not None:
            draft._receipt_sample=draft.sample
            return draft
    except Exception:
        return


def start_receipt(scope,cfg,text,draft):
    """Consume only this request's checked text, after all local routing vetoes."""
    try:
        if (scope is None or draft is None or type(text) is not str
                or text is not draft._screened or draft.reading.text is not text
                or not draft.sample or draft.sample is not draft._receipt_sample
                or draft.task is not None or draft.by_receipt):
            return
        job=activate(cfg,draft)
        if job is not None:
            job.by_receipt=True
            scope.enter_context(job)
            _counts['receipt_start']+=1
            return job
    except Exception:
        return


def on_receipt(scope,cfg,text):
    if scope is not None:
        return start_receipt(scope,cfg,text,receipt_candidate(cfg,text))


def use_receipt(job,cfg,text,frame,detail):
    """Recheck exact input, disclosure settings and context without a new task."""
    try:
        # Only immutable strings screened in this same scope qualify. Require
        # the full original, not just a matching prefix or a matching excerpt.
        # A new receipt creates its own job and runs both privacy checks again.
        if (job.by_receipt and not job.adopted and type(text) is str
                and job._screened is job.reading.text and job._screened==text
                and job.sample is job._receipt_sample and job.sample
                and not frame.stop and not frame.tease and enabled(cfg)):
            import intent_gate
            r=job.reading if detail==job.reading.detail else intent_gate.Reading(text,detail)
            if r.needed(frame.route,frame.feeling):
                job.reading=r
                job.adopted=True
                job.receipt_ready=bool(job._peek())
                if job.receipt_ready:_counts['receipt_ready']+=1
                _counts['receipt_adopted']+=1
                return job
    except Exception:
        pass
    _counts['receipt_rejected']+=1
    if not job.task.done():job.task.cancel()
    return None


class Intake:
    """Start one screened classification alongside local retrieval.

    The caller owns this context until the draft has exited. The classification
    sees only the current excerpt, never a frame, memory, or retrieved detail.
    The existing receipt timer and disconnect check precede activation.
    """
    def __init__(self,cfg,candidate,before_models,settle):
        self.draft=None
        self.open=True
        self.gate=asyncio.create_task(self._admit(cfg,candidate,before_models,settle),
                                      name='private-admission')

    async def _admit(self,cfg,candidate,before_models,settle):
        await before_models(settle)
        if not self.open:return
        job=activate(cfg,candidate)
        if job is not None:
            self.draft=job.__enter__()
            _counts['before_recall']+=1

    def close(self):
        self.open=False
        if not self.gate.done():
            self.gate.cancel()
            self.gate.add_done_callback(_settled)
        elif not self.gate.cancelled():
            self.gate.exception()
        if self.draft is not None:
            self.draft.__exit__(None)
            self.draft=None

    async def take(self,cfg,text,frame,detail):
        # Only join the original receipt gate. Never wait for the model.
        await self.gate
        d=self.draft
        if d is None:return None
        try:
            if (d._screened is text and self.open and not frame.stop
                    and configured(cfg)):
                import intent_gate
                reading=d.reading if detail==d.reading.detail else intent_gate.Reading(text,detail)
                if reading.needed(frame.route,frame.feeling):
                    d.reading=reading
                    if d._peek():
                        d.ready_on_return=True
                        _counts['fresh_during_recall']+=1
                    return d
        except Exception:
            pass
        _counts['context_veto']+=1
        self.close()
        return None


def overlap(scope,cfg,text,frame,before_models):
    """Only unambiguous, self-contained eligibility can precede memory work."""
    try:
        if (scope is None or before_models is None or not isinstance(text,str)
                or not 10<=len(text)<=_MAX_TURN or frame.route not in ('daily','distress','followup')
                or frame.feeling not in ('','support') or frame.tease or frame.stop or frame.returning
                or not configured(cfg)):
            return
        import intent_gate,chat_nuance
        # Short answers and feedback may need prior context to decide whether
        # this is a repair, a joke, or a response to an earlier invitation.
        candidate=prepare(cfg,text,frame,frame.detail,early=True)
        if candidate is None:return
        from memory import private_turn
        r=candidate.reading
        if (r.reference or r.tense or r.phrase or private_turn(text)
                or chat_nuance.ACK.fullmatch(r.words) or chat_nuance._ANSWER.fullmatch(r.words)):
            return
        local=chat_nuance.listen(text,(),distress=frame.route=='distress')
        if local in (chat_nuance._LIGHT,chat_nuance._REPAIR):return
        settle=intent_gate.may_continue(text)
    except Exception:
        return
    intake=Intake(cfg,candidate,before_models,settle)
    scope.callback(intake.close)
    return intake


def plan(cfg, text, frame, detail):
    return activate(cfg,prepare(cfg,text,frame,detail))
