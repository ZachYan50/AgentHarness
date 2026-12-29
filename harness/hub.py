"""Explicit, user-triggered public GGUF downloads. Never receives chat or workspace data."""

from collections import OrderedDict
import hashlib
import ntpath
from pathlib import Path
import re
from urllib.parse import urlsplit

import httpx

from . import __version__
from .common import Problem
from .models import exceeds_limit
from .transfer import Transfer


def repository(raw, *, allow_alias=False):
    raw = raw.strip().strip("/")
    if raw.startswith("https://huggingface.co/"):
        raw = "/".join(urlsplit(raw).path.strip("/").split("/")[:2])
    parts = raw.split("/")
    if (
        len(parts) not in ((1, 2) if allow_alias else (2,))
        or not all(re.fullmatch(r"[\w-][A-Za-z0-9_.-]*", part, re.ASCII) for part in parts)
        or re.search(r"(?i)(?:^|/)(?:hf_|sk-|bsk_)[a-z0-9_-]{16,}", raw)
        or ".." in raw
        or len(raw) > 180
    ):
        raise Problem("请填写公开仓库名，例如 Qwen/Qwen2.5-1.5B-Instruct-GGUF。")
    return raw


def allowed_file(name):
    return bool(
        re.fullmatch(r"[a-zA-Z0-9][\w .+-]{1,165}\.gguf", name, re.I | re.ASCII)
        and not re.search(r"mmproj|imatrix|projector|-\d{5}-of-\d{5}", name, re.I)
        and not ntpath.isreserved(name)
    )


def large_model(name, limit=4):
    if not limit:
        return False
    return any(
        float(n) > limit * (1000 if unit.lower() == "m" else 1)
        for n, unit in re.findall(r"(?:^|[^0-9.])(\d+(?:\.\d+)?)([bm])(?:\b|_)", name, re.I)
    )


def quantization(name):
    match = re.search(
        r"(?:^|[-._ ])((?:UD-)?(?:I?Q[1-8](?:_[A-Z0-9]+)*|BF16|F16|F32|TQ[12]_0))\.gguf$", name, re.I
    )
    return match[1].upper() if match else "GGUF"


def transfer_limit(repo, data, limit):
    total = (data.get("gguf") or {}).get("total")
    if large_model(repo.split("/")[-1], limit) or (type(total) is int and exceeds_limit(total, limit)):
        return f"超过当前 {limit}B 上限，可在「设置 → 推理参数」中调整。"
    return ""


async def safe_redirect(res):
    if res.is_redirect:
        url = res.url.join(res.headers.get("location", ""))
        if (
            url.scheme != "https"
            or url.port not in (None, 443)
            or url.userinfo
            or not (url.host == "huggingface.co" or url.host.endswith((".huggingface.co", ".hf.co")))
        ):
            raise Problem("镜像重定向未通过地址检查。")


def client():
    return httpx.AsyncClient(
        headers={"User-Agent": f"AgentHarness/{__version__}"},
        timeout=httpx.Timeout(65, connect=16),
        limits=httpx.Limits(max_connections=6, max_keepalive_connections=4, keepalive_expiry=25),
        event_hooks={"response": [safe_redirect]},
        follow_redirects=True,
        max_redirects=5,
    )


class Hub:
    def __init__(self, folder, limit=4):
        self.folder = Path(folder)
        self.limit = limit
        self.entries = OrderedDict()
        self.progress = None

    def variants(self, repo, data):
        """Register pinned files. Only opaque IDs returned by this method can start a transfer."""
        revision = data.get("sha")
        if not isinstance(revision, str) or not re.fullmatch(r"[a-f0-9]{40}", revision):
            return []
        reason = transfer_limit(repo, data, self.limit)
        if data.get("gated") or data.get("private") or data.get("disabled"):
            return []
        items = []
        for x in data.get("siblings", []):
            path = x.get("rfilename", "")
            name = path.rsplit("/", 1)[-1]
            size = x.get("size") or 0
            sha = (x.get("lfs") or {}).get("sha256", "")
            if (
                not allowed_file(name)
                or type(size) is not int
                or not 0 < size <= 2**50
                or ".." in path
                or "\\" in path
                or path.startswith("/")
                or len(path) > 1024
                or not isinstance(sha, str)
                or not re.fullmatch("[a-f0-9]{64}", sha)
            ):
                continue
            blocked = reason
            if self.limit and (
                large_model(name, self.limit) or size > max(9_000_000_000, (self.limit + 1) * 4_000_000_000)
            ):
                blocked = f"超过当前 {self.limit}B 上限。"
            token = hashlib.sha256(f"{repo}:{revision}:{path}:{sha}".encode()).hexdigest()
            item = dict(
                id=token,
                repo=repo,
                path=path,
                name=name,
                bytes=size,
                sha=sha,
                revision=revision,
                quant=quantization(name),
                blocked=blocked,
            )
            items.append(item)
            if not blocked:
                self.entries[token] = item
                self.entries.move_to_end(token)
                if len(self.entries) > 2048:
                    self.entries.popitem(last=False)
        priority = ["Q4_K_M", "Q4_K_S", "Q4_0", "Q5_K_M", "Q4_1", "IQ4_XS", "UD-Q4_K_XL", "Q6_K", "Q8_0"]
        items.sort(
            key=lambda x: (
                bool(x["blocked"]),
                priority.index(x["quant"]) if x["quant"] in priority else 99,
                x["bytes"],
            )
        )
        return items

    async def find(self, raw):
        repo = repository(raw)
        if large_model(repo.split("/")[-1], self.limit):
            raise Problem(f"超过设置中的 {self.limit}B 上限。")
        try:
            async with client() as c:
                res = await c.get(f"https://huggingface.co/api/models/{repo}?blobs=true")
                if res.status_code != 200:
                    raise Problem(f"找不到可访问的公开仓库（HTTP {res.status_code}）。")
                data = res.json()
            items = [item for item in self.variants(repo, data) if not item["blocked"]]
            if not items:
                raise Problem("未找到可直接导入的单文件 GGUF，请检查仓库格式及模型参数上限。")
            return items
        except (ValueError, KeyError, TypeError, httpx.HTTPError) as e:
            raise Problem("无法读取 Hugging Face 模型列表，请检查网络，或直接导入已下载的 GGUF。") from e

    async def download(self, ident):
        item = self.entries.get(ident)
        if not item:
            raise Problem("文件信息已过期，请重新打开模型详情。")
        if self.progress is not None:
            raise Problem("已有模型正在下载。")
        transfer = Transfer(self.folder, item, self.limit)
        self.progress = transfer.status
        try:
            return await transfer.run(client)
        finally:
            self.progress = None
