"""Accept only the relay's bounded JPEG preview. Never fetch a link from a draft."""
import base64
import binascii
import struct


def web_segment(result):
    value = result.get('web_jpeg')
    if (result.get('online') is not True or not isinstance(value, str)
            or not 4 <= len(value) <= 320 * 1024 or len(value) % 4):
        return None
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error):
        return None
    # The source worker already decodes and re-encodes RGB via Pillow. Check
    # its baseline JFIF envelope without loading an image codec in either bot.
    if (len(raw) > 240 * 1024 or not raw.startswith(b'\xff\xd8\xff\xe0\x00\x10JFIF\0')
            or not raw.endswith(b'\xff\xd9') or raw.find(b'\xff\xd9') != len(raw) - 2):
        return None
    frame = raw.find(b'\xff\xc0\x00\x11\x08')
    table = raw.find(b'\xff\xc4')
    scan = raw.find(b'\xff\xda\x00\x0c\x03')
    if not 0 < raw.find(b'\xff\xdb') < frame < frame + 9 < table < scan < len(raw) - 16:
        return None
    height, width, channels = struct.unpack_from('>HHB', raw, frame + 5)
    if not (0 < height <= 680 and 0 < width <= 680 and channels == 3):
        return None
    if base64.b64encode(raw).decode('ascii') != value:
        return None
    return {'type':'image', 'data':{'file':'base64://' + value}}
