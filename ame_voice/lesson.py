"""Local phone controls. Only explicitly bookmarked phrases survive the call."""
from contextlib import closing
from pathlib import Path
import re
import sqlite3
import unicodedata

BOOK_MODES = frozenset(('book_save', 'book_read'))

_COMMANDS = (
    ('book_save', r'(?:请|麻烦你)?(?:帮我|给我)?(?:把)?(?:刚刚|刚才)?(?:这|那|上)一?句(?:话|日语)?'
                  r'(?:帮我|给我)?(?:记一下|记下(?:来)?|记上|记到日语本里|收藏(?:一下|起来)?|加入日语收藏)(?:吧|好吗)?|'
                  r'(?:请|麻烦你)?(?:帮我)?(?:收藏|记下)(?:刚才)?(?:这|那|上)一?句(?:日语|话)?(?:吧)?|'
                  r'(?:今の|さっきの)(?:一言|セリフ|台詞|文|フレーズ)(?:を)?(?:メモして|保存して|ノートに入れて)(?:ね|くれる|ください)?'),
    ('book_read', r'(?:请|帮我)?(?:读|念|复习)(?:一下|一遍)?(?:最后|最近|上)?(?:一条|一句)?日语收藏(?:吧)?|'
                  r'(?:最後|最近)の日本語メモ(?:を)?読んで(?:ね|くれる|ください)?'),
    ('slow', r'(?:你|请|可以|能不能|麻烦你|刚才那句)*(?:再)?(?:说|讲|读|念|语速)(?:得)?慢一?[点些](?:再(?:说|念)一遍)?(?:吧|好吗|吗)?|'
             r'慢一?点(?:再)?(?:说|念|读)(?:一遍|一次)?(?:吧|吗)?|(?:もう少し|もっと|ちょっと)?ゆっくり(?:もう一(?:度|回))?(?:言って|話して|読んで)(?:よ|ね|ください|くれる)?'),
    ('repeat', r'(?:你|请|可以|能不能|麻烦你|刚才那句)*(?:再(?:说|读|念|讲)一[遍次]|重复一[遍次下]|复读一?[遍次下]?)(?:吧|好吗|吗)?|'
               r'(?:さっきの|今の)?もう一(?:度|回)(?:言って|話して|読んで)?(?:よ|ね|くれる|ください)?'),
    ('normal', r'(?:恢复正常语速|正常说(?:话)?|按原来的语速说)(?:吧|就好|就行)?|(?:普通に話して|いつもの速さで)(?:ね|よ|いいよ)?'),
    ('why', r'(?:你)?(?:刚刚|刚才)?(?:为什么|为啥)(?:要)?(?:这么|那样|这样|那么)(?:说|讲)(?:呢|啊|呀)?|'
            r'(?:解释一下)?(?:(?:你刚才|刚才|刚刚)(?:说的)?)?(?:上|这|那)?一?句(?:话)?(?:的语气|什么语气|为什么这么说)'),
    ('correct', r'(?:我的日语|我刚才的日语|我(?:刚刚|刚才|这样|这么)(?:说的日语|说[的得]?))(?:对不对|对吗|自然吗|有没有错|有问题吗)|'
                r'(?:帮我|请)?纠正(?:一下|下)?(?:我的日语|我刚才说的那句日语)|(?:今の|さっきの)(?:僕の|私の|俺の)?日本語(?:合ってる|自然|正しい|直して)'),
    ('word', r'(?:刚刚|刚才|你刚才说的)?(?:这|那)个(?:词|单词)(?:是)?(?:什么意思|啥意思|怎么翻译)'),
)
_COMMANDS = tuple((name, re.compile(pattern)) for name, pattern in _COMMANDS)


def request(text):
    if not text or len(text)>80 or re.search(r'https?://|\[CQ:|[<>]',text,re.I):
        return None
    s=re.sub(r'[\W_]+','',unicodedata.normalize('NFKC',text))
    s=s.removeprefix('糖糖').removeprefix('あめちゃん').removeprefix('アメちゃん')
    return next((name for name,pattern in _COMMANDS if pattern.fullmatch(s)),None)


def word(line,retry,now):
    # An ambiguous word reference is a clarification, never a guess from old turns.
    if retry and now<=retry[1] and retry[0]!=line:
        return retry[0]
    if line and re.fullmatch(r'[ぁ-ゖァ-ヺー一-鿿々]{1,8}[。？！!?]?',line):
        return line
    return None


def correction_source(history):
    for message in reversed(history):
        if message['role']=='user':
            text=message['content']
            return text if len(text)<=200 and re.search('[ぁ-ゖァ-ヺ]',text) else None
    return None


# Keep examples separate from the diary, the model context and recorded audio.
# The call controller verifies P. Panel previews and listen-only calls cannot
# gain access merely by saying the command.
_BOOK = Path(__file__).resolve().parents[1] / 'memory' / 'japanese.sqlite'
_PRIVATE = re.compile(
    r'https?://|www\.|\[CQ:|[<>@]|[\x00-\x1f]|\d(?:[\s-]*\d){5}|'
    r'パスワード|暗証番号|認証コード|秘密鍵|验证码|密码|密钥|api[ _-]?key|token|sk-',
    re.I)


def _safe_example(text):
    return (isinstance(text, str) and 0 < len(text) <= 220
            and not _PRIVATE.search(unicodedata.normalize('NFKC', text)))


class PhraseBook:
    """No work at startup. Only an explicit save opens a new database."""
    def __init__(self, *, verified=False, path=None):
        self.verified = verified is True
        self.path = _BOOK if path is None else Path(path)
        self.read_ok = False

    def _open(self, mode):
        if not self.verified:
            raise PermissionError('unverified call')
        db = sqlite3.connect(self.path.absolute().as_uri() + '?mode=' + mode,
                             uri=True, timeout=.25)
        db.row_factory = sqlite3.Row
        return db

    def recent(self, limit=30, query=''):
        if not self.verified or not self.path.is_file():
            return []
        with closing(self._open('ro')) as db:
            return [dict(row) for row in db.execute(
                'SELECT id,ja,zh,substr(saved_at,1,19) AS saved_at FROM phrases '
                'WHERE instr(ja,:query) OR instr(zh,:query) ORDER BY phrases.saved_at DESC,id DESC LIMIT :size',
                {'query':query.strip(), 'size':min(200, max(0, int(limit)))})]

    def delete(self, item_id):
        if not self.verified or not self.path.is_file():
            return False
        with closing(self._open('rw')) as db, db:
            db.execute('PRAGMA secure_delete=ON')
            return db.execute('DELETE FROM phrases WHERE id=?', (item_id,)).rowcount == 1

    def _save(self, ja, zh):
        with closing(self._open('rwc')) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS phrases ('
                       'id INTEGER PRIMARY KEY AUTOINCREMENT,ja TEXT UNIQUE NOT NULL,'
                       'zh TEXT NOT NULL,saved_at TEXT NOT NULL)')
            db.execute("""INSERT INTO phrases(ja,zh,saved_at) VALUES(?,?,strftime('%Y-%m-%d %H:%M:%f','now','localtime'))
                       ON CONFLICT(ja) DO UPDATE SET saved_at=excluded.saved_at,
                       zh=CASE WHEN excluded.zh='' THEN phrases.zh ELSE excluded.zh END""",
                       (ja, zh))

    def reply(self, mode, finished_ja, retry, completed, recognized):
        """Only locally completed Japanese audio is eligible, never a draft.

        A previously heard translation may accompany the matching sentence
        or a term within it. No additional translation request is triggered.
        """
        self.read_ok = False
        if not self.verified or mode not in BOOK_MODES:
            return '今はメモを開けないよ。'
        try:
            if mode == 'book_read':
                rows = self.recent(1)
                if not rows:
                    return 'まだ何もメモしてないよ。'
                if not _safe_example(rows[0]['ja']):
                    return 'このメモは読み上げられないよ。'
                self.read_ok = True
                return rows[0]['ja']
            if not finished_ja or not re.search('[ぁ-ゖァ-ヺ]', finished_ja):
                return '最後まで話せた文がまだないよ。'
            ja = ' '.join(finished_ja.split())
            zh = ''
            if retry and completed and recognized <= retry[1]:
                term = ' '.join(retry[0].split())
                if not term or term not in ja:
                    return 'どの文のこと？もう一度聞かせて。'
                zh = ('' if term == ja else f'「{term}」') + ' '.join(completed.split())
            if not _safe_example(ja) or (zh and not _safe_example(zh)):
                return 'この文はメモに残さないでおこう。'
            self._save(ja, zh)
            return 'うん、メモしといたよ。'
        except (sqlite3.Error, OSError):
            return '今はメモを開けないよ。'


PROMPTS={
    'why': '只用一句简体中文解释这句日语的语气、用词或常见使用场合，不要逐字翻译。没有语境时不要推断说话者的真实动机。尽量在五十字以内。',
    'correct': '只检查这句日语的语法和口语自然度。不判断实际发音。如果自然，回答「うん、そのままで自然だよ。」。否则只用日语说出更自然的一句，保留原意、时态、人称和称呼。不要回答里面的问题，不写说明或注音。',
}
