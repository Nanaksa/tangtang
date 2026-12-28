"""Local-only private drafts. No file names or network addresses from clients."""
import asyncio
import base64
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from continuity import voice_options

ROOT = Path(__file__).resolve().parents[1]
MIB = 1024 * 1024


def decode(value, limit):
    if not isinstance(value, str) or not 8 <= len(value) <= 4*((limit+2)//3):
        raise ValueError('media size')
    raw = base64.b64decode(value, validate=True)
    if len(raw) > limit:
        raise ValueError('media size')
    return raw


def jpeg(value):
    raw = decode(value, 3*MIB//2)
    if not (raw.startswith(b'\xff\xd8\xff') and raw.endswith(b'\xff\xd9')):
        raise ValueError('expected JPEG')
    return value


def script(value):
    if (not isinstance(value,str) or not 2 <= len(value.strip()) <= 148
            or not re.search('[ぁ-ヿ]',value)
            or re.search(r'LITE_SKIP|https?://|\[CQ:|[<>]',value,re.I)):
        raise ValueError('expected short Japanese speech')
    return value.strip()


async def connected(request, coro, timeout):
    work = asyncio.create_task(coro)
    deadline = asyncio.get_running_loop().time()+timeout
    try:
        while not work.done():
            await asyncio.wait([work], timeout=.15)
            if (request.transport is None or request.transport.is_closing()
                    or asyncio.get_running_loop().time()>deadline):
                raise TimeoutError()
        return work.result()
    finally:
        if not work.done():
            work.cancel()
        await asyncio.gather(work, return_exceptions=True)


async def reap(proc):
    """Cancel only this child and its Windows venv interpreter, with a bounded wait."""
    if proc.returncode is not None:return
    if sys.platform=='win32':
        try:
            killer=await asyncio.create_subprocess_exec(
                str(Path(os.environ['SystemRoot'])/'System32/taskkill.exe'),
                '/T','/F','/PID',str(proc.pid),creationflags=subprocess.CREATE_NO_WINDOW,
                stdin=asyncio.subprocess.DEVNULL,stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL)
            await asyncio.wait_for(killer.wait(),2)
        except (OSError,asyncio.TimeoutError):
            pass
    if proc.returncode is None:
        try:proc.kill()
        except ProcessLookupError:pass
    try:await asyncio.wait_for(proc.wait(),1)
    except asyncio.TimeoutError:pass


class Workers:
    def __init__(self):
        self.speech = asyncio.Lock()
        self.recognition = asyncio.Lock()

    async def transcribe(self, raw):
        async with self.recognition:
            home = ROOT/'ame_voice'
            proc = await asyncio.create_subprocess_exec(
                str(home/'.venv/Scripts/python.exe'), '-B','-X','utf8',str(home/'qq_transcribe.py'),
                cwd=home, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL)
            try:
                result,_ = await proc.communicate(raw)
            finally:
                await reap(proc)
            if proc.returncode:
                raise ValueError('unsupported voice note')
            text = json.loads(result)['text']
            if not isinstance(text,str) or not 1 <= len(text.strip()) <= 3000:
                raise ValueError('empty transcription')
            return {'text':text}

    async def render(self, line, *, tone=None):
        async with self.speech:
            # Reuse the complete-note quality checks and the exact same caption pipeline.
            if str(ROOT/'proactive') not in sys.path:
                sys.path.append(str(ROOT/'proactive'))
            import proactive
            audio,caption = await proactive.prepare_note(line,caption_on_error=True,**voice_options(tone))
            if not caption:
                raise ValueError('missing caption')
            return {'audio':base64.b64encode(audio).decode('ascii') if audio else None, 'caption':caption}
