"""One bounded in-memory voice note. No capture device, path, URL or transcript log."""
import io
import json
import sys

import numpy as np
import soundfile as sf


def samples(raw):
    if not 8 <= len(raw) <= 5*1024*1024:
        raise ValueError('audio size')
    with sf.SoundFile(io.BytesIO(raw)) as src:
        rate = src.samplerate
        if (src.format not in ('WAV','WAVEX','FLAC','OGG','MP3','MPEG')
                or src.channels not in (1,2) or not 8000 <= rate <= 48000
                or not .24*rate <= src.frames <= 90*rate):
            raise ValueError('audio format')
        x = src.read(90*rate+1, dtype='float32',always_2d=True).mean(axis=1)
    if not .24*rate <= len(x) <= 90*rate or not np.isfinite(x).all():
        raise ValueError('audio contents')
    return np.clip(x,-1,1),rate


def run(raw):
    x,rate = samples(raw)
    from hearing import Recognizer
    text,_ = Recognizer().transcribe(x,rate,recover=True)
    if not text:
        raise ValueError('no speech')
    return {'text':text}


if __name__ == '__main__':
    try:
        print(json.dumps(run(sys.stdin.buffer.read(5*1024*1024+1))))
    except Exception:
        sys.exit(2)
