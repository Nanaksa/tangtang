"""Bounded QQ image views. No files, URLs, prompts or user metadata in the output."""
from __future__ import annotations

import base64
import io
import math
import re
import unicodedata

MAX_JPEG = 1536 * 1024
MAX_PIXELS = 26_000_000
MAX_ANIM_PIXELS = 2_000_000
MAX_SCAN_PIXELS = 12_000_000  # per pass, including unchanged GIF frames
MAX_SCAN_FRAMES = 24
MAX_DETAIL = 2560
PHOTO = 1280

# Labels are literals. Do not insert any user-supplied text in model-facing labels.
_REGIONS = (
    ('右下角', 1, 1, r'右下|下右|bottom[ -]?right'),
    ('左下角', -1, 1, r'左下|下左|bottom[ -]?left'),
    ('右上角', 1, -1, r'右上|上右|top[ -]?right'),
    ('左上角', -1, -1, r'左上|上左|top[ -]?left'),
    ('顶部', 0, -1, r'顶部|頂部|上方中间|正上方|最上|上面|上[边邊方部半側侧端]|上の方|最初の行'),
    ('底部', 0, 1, r'底部|最下|下面|下[边邊方部半側侧端]|下の方|最后一行|最後の行'),
    ('左侧', -1, 0, r'左[边邊侧側半面端]|左の方'),
    ('右侧', 1, 0, r'右[边邊侧側半面端]|右の方'),
    ('中间', 0, 0, r'正?中[间間央部]|真ん中|中心区域'),
)
_DETAIL = re.compile(
    r'截图|截屏|截圖|屏幕|小字|文字|数字|数值|字号|战绩|傷害|伤害|装备|属性|词条|抽卡|'
    r'游戏|绝区零|怪物猎人|怪猎|倒计时|贯穿瓶|闪光弹|狩猎|任务目标|战报|配装|聊天记录|图表|表格|比分|对比|比较|读一下|写[的了着]|识别|看清|放大|细节|'
    r'スクショ|ゲーム|数値|スコア|比較|何て書|なんて書|読んで|拡大|細か|'
    r'\b(?:screenshot|stats?|score|ocr|read|zoom|compare)\b', re.I)


def region(text: str) -> str:
    line = unicodedata.normalize('NFKC', text)
    return next((name for name, _, _, pattern in _REGIONS if re.search(pattern, line, re.I)), '')


def wants_detail(text: str) -> bool:
    return bool(region(text) or _DETAIL.search(text))


def _rgb(view, limit):
    from PIL import Image
    view.thumbnail((limit, limit), Image.Resampling.LANCZOS)
    if view.mode == 'RGB' and 'transparency' not in view.info:
        out = view
    elif view.mode in ('LA', 'RGBA', 'PA') or 'transparency' in view.info:
        rgba = view.convert('RGBA')
        out = Image.new('RGB', view.size, 'white')
        out.paste(rgba, mask=rgba.getchannel('A'))
    else:
        out = view.convert('RGB')
    out.info.clear()
    return out


def _encode(view, limit):
    from PIL import Image
    out = _rgb(view, limit)
    # Busy full-resolution screenshots may exceed the relay's hard limit.
    # Preserve resolution on the first retry and then resize to the measured budget.
    for quality in ((91, 80, 79, 75) if limit > PHOTO else (84, 77, 74, 72)):
        buf = io.BytesIO()
        out.save(buf, 'JPEG', quality=quality)
        if buf.tell() <= MAX_JPEG:
            return base64.b64encode(buf.getvalue()).decode('ascii')
        if quality <= 80:
            edge = max(1, int(max(out.size) * min(.85, .90 * math.sqrt(MAX_JPEG / buf.tell()))))
            out.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    raise ValueError('oversize jpeg')


def _screenshot(image):
    from PIL import Image, ImageChops
    w, h = image.size
    # Common transferred screen captures have already lost their original filename.
    if image.format in ('PNG', 'WEBP') and max(w, h) / min(w, h) >= 1.55:
        return True
    # A combination of flat regions and sharp edges also survives QQ re-encoding.
    sample = image.resize((192, 192), Image.Resampling.NEAREST).convert('L')
    delta = ImageChops.difference(sample.crop((1, 0, 192, 192)), sample.crop((0, 0, 191, 192)))
    hist = delta.histogram()
    return sum(hist[:4]) > .53 * sum(hist) and sum(hist[55:]) > .006 * sum(hist)


def _crop(image, target):
    _, dx, dy, _ = next(row for row in _REGIONS if row[0] == target)
    w, h = image.size
    # Cover more than half each selected axis, so text straddling a midline survives.
    # Clip the long axis of panoramas so a region doesn't become another long strip.
    def axis(size, direction, other, center):
        ratio = .62 if direction or center else 1
        width = min(size, MAX_DETAIL, max(1, round(size * ratio)), max(1024, 2 * other))
        start = 0 if direction < 0 else size - width if direction > 0 else (size - width) // 2
        return start, start + width
    x, right = axis(w, dx, h, not (dx or dy))
    y, bottom = axis(h, dy, w, not (dx or dy))
    return image.crop((x, y, right, bottom))


def _strips(image, slots):
    w, h = image.size
    length = max(w, h)
    n = min(slots, max(2, math.ceil(length / 2250)))
    margin = min(96, max(20, length // (20 * n)))
    direction = '从上到下' if h > w else '从左到右'
    data, labels = [], []
    for idx in range(n):
        lo = max(0, idx * length // n - margin)
        hi = min(length, (idx + 1) * length // n + margin)
        box = (0, lo, w, hi) if h > w else (lo, 0, hi, h)
        data.append(_encode(image.crop(box), MAX_DETAIL))
        labels.append(f'长图分段{idx+1}/{n}（{direction}，相邻重叠）')
    return data, labels


def _frames(source, slots):
    from PIL import ImageChops
    pixels = source.width * source.height
    # No n_frames or endless traversal. Store small, composited signatures only.
    samples = []
    for i in range(min(MAX_SCAN_FRAMES, MAX_SCAN_PIXELS // pixels)):
        try:
            source.seek(i)
        except EOFError:
            break
        if source.width * source.height != pixels:
            raise ValueError('oversize frame')
        # Pillow resizes the first palette frame with NEAREST unless we first
        # normalize it to the same color mode as subsequent composited frames.
        sig = _rgb(source.convert('RGBA'), 96)
        ranges = sig.getextrema()
        if max(end for _, end in ranges) - min(start for start, _ in ranges) <= 8:
            continue
        if any(max(d[1] for d in ImageChops.difference(sig, prev).getextrema()) <= 8
               for _, prev in samples):
            continue
        samples.append((i, sig))
    # First, most different intermediate, last distinct state, always chronological.
    if not samples:
        selected = [0]
    elif slots == 1 or len(samples) == 1:
        selected = [samples[0][0]]
    else:
        selected = [samples[0][0], samples[-1][0]]
        if slots == 3 and len(samples) > 2:
            def score(pair):
                idx, view = pair
                distances = []
                for _, ref in (samples[0], samples[-1]):
                    hist = ImageChops.difference(view, ref).histogram()
                    distances.append(sum((i % 256) * n for i, n in enumerate(hist)))
                return min(distances), -abs(2 * idx - sum(selected))
            selected.insert(1, max(samples[1:-1], key=score)[0])
    data, labels = [], []
    for idx in selected:
        source.seek(idx)
        data.append(_encode(source.copy(), PHOTO))
        labels.append(f'动图关键帧{len(data)}/{len(selected)}（按时间顺序）'
                      if len(selected) > 1 else 'GIF单帧（仅静态）')
    return data, labels


def render(raw: bytes, text: str, slots: int = 3) -> tuple[list[str], list[str]]:
    """Return bounded, metadata-free JPEGs and their trusted, ordered view labels."""
    from PIL import Image, ImageOps
    if type(slots) is not int or not 1 <= slots <= 3:
        raise ValueError('invalid view budget')
    if not isinstance(raw, bytes) or not 0 < len(raw) <= 10 * 1024 * 1024:
        raise ValueError('invalid image size')
    with Image.open(io.BytesIO(raw), formats=('JPEG', 'PNG', 'WEBP', 'GIF')) as image:
        pixels = image.width * image.height
        if not pixels or pixels > MAX_PIXELS or max(image.size) > 65535:
            raise ValueError('oversize image')
        if image.format == 'GIF':
            if pixels <= MAX_ANIM_PIXELS:
                return _frames(image, slots)
            return [_encode(image, PHOTO)], ['GIF单帧（仅静态）']
        ImageOps.exif_transpose(image, in_place=True)
        width, height = image.size
        long = max(width, height) >= 1536 and max(width, height) >= 2.4 * min(width, height)
        target = region(text)
        detail = long or bool(target or _DETAIL.search(text))
        if slots > 1 and target and min(width, height) >= 32:
            # Crop before thumbnail() mutates the overview.
            close_up = _encode(_crop(image, target), MAX_DETAIL)
            return [_encode(image, PHOTO), close_up], ['静态全图', target + '局部（原图裁切）']
        if long and slots > 1:
            return _strips(image, slots)
        limit = MAX_DETAIL if detail else PHOTO
        if limit == PHOTO and max(width, height) > PHOTO and _screenshot(image):
            limit = MAX_DETAIL
        return [_encode(image, limit)], ['高清全图' if limit > PHOTO else '静态全图']
