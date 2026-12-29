"""Stream command output without retaining the full pipe on either desktop OS."""

from __future__ import annotations

import asyncio
from contextlib import suppress

from .common import Problem, clean

_TEXT_LIMIT = 24_000
# Four bytes per Unicode code point, plus room to redact tokens across the cut.
_CAPTURE_BYTES = (_TEXT_LIMIT + 256) * 4


async def command_result(proc, seconds, name):
    data = bytearray()
    omitted = False
    try:
        async with asyncio.timeout(seconds):
            while chunk := await proc.stdout.read(16_384):
                room = _CAPTURE_BYTES - len(data)
                if room:
                    data.extend(chunk[:room])
                omitted |= len(chunk) > room
            await proc.wait()
    except TimeoutError as exc:
        raise Problem(f"{name} 超过 {seconds} 秒，已终止。") from exc
    text = clean(data.decode("utf-8", "replace"))
    truncated = omitted or len(text) > _TEXT_LIMIT
    if truncated:
        text = text[:_TEXT_LIMIT] + "\n…（命令输出已截断）"
    return {"exitCode": proc.returncode, "text": text, "truncated": truncated}


async def reap_command(proc):
    """The platform already closed the job/process group. Drain paused pipes before wait()."""
    if proc.returncode is None:
        with suppress(ProcessLookupError):
            proc.kill()
    if proc.returncode is not None and proc.stdout.at_eof():
        return
    # A descendant outside the process group could still hold the write end.
    with suppress(TimeoutError, BrokenPipeError, ConnectionResetError):
        async with asyncio.timeout(2):
            while await proc.stdout.read(65_536):
                pass
            await proc.wait()
