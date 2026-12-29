"""One resumable public download. Disk I/O and validation never publish a partial model."""

from __future__ import annotations

import asyncio
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import threading
import time
from urllib.parse import quote

import httpx

from .common import Problem, rename_new, uid
from .models import inspect_model

CHUNK = 512 * 1024


def _identity(path):
    if path.is_symlink() or path.is_junction():
        raise Problem("临时文件异常，已停止写入。")
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    if st.st_nlink != 1 or not stat.S_ISREG(st.st_mode):
        raise Problem("临时文件异常，已停止写入。")
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def _range(response, offset, size):
    if response.status_code == 200:
        start, end = 0, size - 1
    elif response.status_code == 206:
        match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("content-range", ""))
        if not match:
            raise Problem("续传范围不完整，已保留下载进度。")
        start, end, total = map(int, match.groups())
        if start != offset or not start <= end < size or total != size:
            raise Problem("续传范围与文件不符，已保留下载进度。")
    else:
        raise Problem(f"模型下载失败（HTTP {response.status_code}）。")
    declared = response.headers.get("content-length")
    if (
        response.headers.get("content-encoding", "identity").lower() != "identity"
        or declared is not None
        and declared != str(end - start + 1)
    ):
        raise Problem("下载大小异常，已保留下载进度。")
    return start, end


class Transfer:
    def __init__(self, folder: Path, item, limit):
        self.folder = folder
        self.item = item
        self.limit = limit
        self.dest = folder / item["name"]
        self.staging = folder / (".partial-" + item["sha"] + ".gguf.tmp")
        self.size = item["bytes"]
        self.status = dict(
            name=item["name"], repo=item["repo"], current=0, total=self.size, stage="正在下载", rate=0
        )

    async def receive(self, client, identity):
        offset = identity[2] if identity else 0
        self.status["current"] = offset
        item = self.item
        url = f"https://huggingface.co/{item['repo']}/resolve/{item['revision']}/{quote(item['path'])}?download=true"
        headers = {"Accept-Encoding": "identity"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        async with client() as c, c.stream("GET", url, headers=headers) as response:
            start, end = _range(response, offset, self.size)
            if _identity(self.staging) != identity:
                raise Problem("临时文件已变化，请重新打开模型详情。")
            with self.staging.open("r+b" if identity else "x+b") as out:
                info = os.fstat(out.fileno())
                if (
                    info.st_nlink != 1
                    or not stat.S_ISREG(info.st_mode)
                    or (identity and (info.st_dev, info.st_ino, info.st_size) != identity[:3])
                ):
                    raise Problem("请检查模型下载目录，临时文件已变化。")
                out.seek(start)
                last, mark = start, time.monotonic()
                async for block in response.aiter_bytes(CHUNK):
                    if out.tell() + len(block) > end + 1:
                        raise Problem("下载大小异常。")
                    # A CDN may ignore Range. Compare the old prefix instead of
                    # truncating a good partial file if the retry disconnects.
                    skip = min(max(0, offset - out.tell()), len(block))
                    if skip and out.read(skip) != block[:skip]:
                        raise Problem("已下载部分与当前文件不符，请清除该下载记录后重试。")
                    if len(block) > skip:
                        out.write(block[skip:])
                    current = out.tell()
                    self.status["current"] = max(offset, current)
                    elapsed = time.monotonic() - mark
                    if elapsed >= 0.6:
                        rate = (current - last) / elapsed
                        old = self.status["rate"]
                        self.status["rate"] = round(0.7 * old + 0.3 * rate if old else rate)
                        last, mark = current, time.monotonic()
                    await asyncio.sleep(0)
                if out.tell() != end + 1:
                    raise Problem("下载中断，下次可继续。")

    def _hash(self, stop):
        digest = hashlib.sha256()
        with self.staging.open("rb") as f:
            while not stop.is_set():
                block = f.read(2 * 1024 * 1024)
                if not block:
                    return digest.hexdigest()
                digest.update(block)
                self.status["current"] = f.tell()
        return None

    async def verify(self):
        identity = _identity(self.staging)
        if not identity or identity[2] != self.size:
            raise Problem("下载中断，下次可继续。")
        self.status.update(stage="正在校验", current=0, rate=0)
        stop = threading.Event()
        worker = asyncio.create_task(asyncio.to_thread(self._hash, stop))
        try:
            digest = await asyncio.shield(worker)
        except asyncio.CancelledError:
            stop.set()
            await worker
            raise
        if _identity(self.staging) != identity:
            raise Problem("校验期间文件已变化，未导入模型。")
        if digest != self.item["sha"]:
            self.staging.unlink()
            raise Problem("SHA-256 校验失败，已清除不完整文件。")

    async def run(self, client):
        self.folder.mkdir(exist_ok=True, parents=True)
        if self.dest.exists() or self.dest.is_symlink():
            raise Problem("同名模型已存在，请直接从本地导入。")
        identity = _identity(self.staging)
        offset = identity[2] if identity else 0
        if offset > self.size:
            raise Problem("续传文件大小异常，请检查模型目录。")
        if offset < self.size:
            if shutil.disk_usage(self.folder).free < self.size - offset + 100_000_000:
                raise Problem("模型目录剩余空间不足。")
            try:
                await self.receive(client, identity)
            except httpx.HTTPError as e:
                raise Problem("网络中断。再次选择相同模型即可继续下载。") from e
        await self.verify()
        # The last two renames and header check are deliberately not cancellable.
        candidate = self.folder / (".validated-" + uid() + ".gguf")
        rename_new(self.staging, candidate)
        try:
            inspect_model(candidate, limit=self.limit)
            rename_new(candidate, self.dest)
        except FileExistsError as e:
            raise Problem("同名模型已存在，未覆盖。") from e
        finally:
            candidate.unlink(missing_ok=True)
        return self.dest
