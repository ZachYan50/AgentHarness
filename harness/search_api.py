"""Fixed search endpoints. Never send authentication to a result page or redirect."""

from __future__ import annotations

import asyncio
import html
import json
import re

import httpx

from .common import Problem, clean, seal, uid, unseal
from .websearch import checked_query, compact, result_url, tls_context

BRAVE = "Brave"
DEEPSEEK = "DeepSeek"
ENDPOINTS = {
    BRAVE: "https://api.search.brave.com/res/v1/web/search",
    DEEPSEEK: "https://api.deepseek.com/v1/tools/search",
}
SAFE = ("moderate", "strict", "off")
PROVIDERS = {"smart": BRAVE, "deep": DEEPSEEK}
MODES = tuple(PROVIDERS)


def validate(name, key):
    prefix = "bsk_" if name == BRAVE else "sk-"
    if not isinstance(key, str) or not re.fullmatch(prefix + r"[A-Za-z0-9_-]{16,220}", key.strip()):
        raise Problem(f"请填写完整的 {name} 搜索密钥。")
    return key.strip()


class SearchKeys:
    def __init__(self, home):
        self.home = home

    def path(self, name):
        if name not in (BRAVE, DEEPSEEK):
            raise Problem("未知搜索服务。")
        return self.home / ("search-" + name.lower() + (".dpapi"))

    def status(self):
        return {name: self.path(name).is_file() for name in ENDPOINTS}

    def get(self, name):
        path = self.path(name)
        try:
            return validate(name, unseal(path.read_bytes(), self.home).decode())
        except (Problem, OSError, ValueError) as exc:
            raise Problem(f"{name} 密钥不可用，请在工具权限中重新配置。") from exc

    def save(self, name, key):
        path = self.path(name)
        if key is None:
            path.unlink(missing_ok=True)
            return
        data = validate(name, key).encode()
        temp = path.with_suffix("." + uid() + ".tmp")
        try:
            encrypted = seal(data, self.home)
            with temp.open("xb") as handle:
                handle.write(encrypted)
            temp.replace(path)
        except Exception as exc:
            raise Problem("未能加密保存搜索密钥。") from exc
        finally:
            temp.unlink(missing_ok=True)


def plain_text(raw, size):
    if not isinstance(raw, str):
        return ""
    return clean(compact(html.unescape(re.sub(r"<[^>]{1,160}>", " ", raw))))[:size]


def parse(name, payload):
    data = payload.get("web") if name == BRAVE else payload
    if name == BRAVE and not data and "query" in payload and "error" not in payload:
        return []
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise Problem(f"{name} 返回了无法识别的数据。")
    rows = []
    for i, item in enumerate(data["results"][:10]):
        if not isinstance(item, dict):
            continue
        link = item.get("url")
        if not isinstance(link, str) or not link.startswith(("https://", "http://")):
            continue
        link = result_url(link)
        title = plain_text(item.get("title"), 160)
        if not link or not title:
            continue
        snippet = plain_text(item.get("description") or item.get("summary") or item.get("snippet"), 530)
        date = plain_text(item.get("page_age") or item.get("date"), 24)
        if re.match(r"^\d{4}-\d\d-\d\d", date):
            snippet = date[:10] + " " + snippet
        rows.append(dict(url=link, title=title, snippet=snippet, rank=14 - i))
    return rows


async def request(keys, name, query, safe="moderate"):
    q = checked_query(query)
    key = keys.get(name)
    if name == BRAVE and safe not in SAFE:
        raise Problem("无效的 Brave 过滤选项。")
    if name == BRAVE:
        method = "GET"
        args = dict(
            headers={"X-Subscription-Token": key},
            params=dict(
                q=q,
                count=10,
                result_filter="web",
                country="ALL",
                safesearch=safe,
                search_lang="zh-hans" if re.search(r"[\u3400-\u9fff]", q) else "en",
                text_decorations="false",
                spellcheck="false",
            ),
        )
    else:
        method = "POST"
        args = dict(
            headers={"Authorization": "Bearer " + key}, json=dict(query=q, count=10, need_content=False)
        )
    try:
        async with (
            asyncio.timeout(9),
            httpx.AsyncClient(verify=tls_context(), follow_redirects=False, timeout=8) as client,
            client.stream(method, ENDPOINTS[name], **args) as response,
        ):
            if response.status_code != 200:
                detail = {401: "请检查密钥", 403: "请检查密钥权限", 402: "可用额度不足", 429: "服务限流"}.get(
                    response.status_code, "搜索服务异常"
                )
                raise Problem(f"{name} {detail}（HTTP {response.status_code}）。")
            body = bytearray()
            async for part in response.aiter_bytes(65536):
                body.extend(part)
                if len(body) > 2_000_000:
                    raise Problem(f"{name} 响应过大。")
            payload = json.loads(body)
            if not isinstance(payload, dict):
                raise ValueError()
            return parse(name, payload)
    except (TimeoutError, httpx.HTTPError, OSError, ValueError, RecursionError) as exc:
        raise Problem(f"{name} 未能连接或响应异常。") from exc
