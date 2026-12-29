"""Small-model retrieval. Derive outbound terms only from the checked public query."""

from __future__ import annotations

import asyncio
import datetime as dt
import re
import time
from collections import Counter
from urllib.parse import parse_qsl, urlsplit

from . import search_api
from .browser import public_address
from .common import Problem
from .search_api import PROVIDERS, SearchKeys
from .websearch import checked_query, compact, score, seeds, terms, public_url

MULTI = re.compile(
    r"对比|比较|社区|第三方|评测|媒体|不同来源|多个来源|新闻|报道|论坛|compare|review|\bvs\.?\b|github|hugging\s*face|gguf",
    re.I,
)
LEXICON = (
    ("人工智能", "AI"),
    ("大语言模型", "LLM"),
    ("语言模型", "language model"),
    ("最新", "latest"),
    ("模型", "model"),
    ("发布", "release"),
    ("版本", "version"),
    ("价格", "pricing"),
    ("费用", "pricing"),
    ("对比", "comparison"),
    ("比较", "comparison"),
    ("区别", "differences"),
    ("性能", "performance"),
    ("评测", "benchmark"),
    ("测试", "test"),
    ("文档", "documentation"),
    ("教程", "tutorial"),
    ("部署", "deployment"),
    ("开源", "open source"),
    ("量化", "quantization"),
    ("下载", "download"),
    ("更新", "updates"),
    ("配置", "configuration"),
    ("要求", "requirements"),
    ("政策", "policy"),
    ("研究", "research"),
    ("论文", "paper"),
    ("支持", "support"),
    ("新闻", "news"),
    ("安全", "security"),
    ("官网", "official"),
    ("官方", "official"),
    ("参数", "specifications"),
    ("原理", "explained"),
    ("时间", "date"),
    ("漏洞", "vulnerability"),
    ("隐私", "privacy"),
    ("免费", "free"),
    ("额度", "credits"),
    ("搜索", "search"),
    ("收费", "pricing"),
    ("内存", "memory"),
)


def expand(query):
    """Conservative rewrites. Preserve proper names, quoted phrases and site scopes."""
    if re.search(r'["“”]|(?:site|inurl|filetype):', query, re.I):
        return []
    candidates = []
    alt = query
    for cn, en in LEXICON:
        alt = alt.replace(cn, " " + en + " ")
    if alt != query:
        alt = re.sub(
            r"叫什么名字|叫什么|多少钱|怎么样|是多少|什么时候|如何|怎么|哪些|什么|现在|目前|有关|之间|以及|的|是|和|与|及|有|吗|[？?，,。]",
            " ",
            alt,
        )
        if re.search(r"[a-zA-Z0-9]", query) or re.search(r"[\u3400-\u9fff]", alt):
            candidates.append(compact(alt))
    elif not re.search(r"[\u3400-\u9fff]", query):
        for cn, en in LEXICON:
            alt = re.sub(r"\b" + re.escape(en) + r"\b", cn, alt, flags=re.I)
        candidates.append(alt)
    parts = re.split(
        r"(?:[;；]|以及|同时|另外|分别查|[和与](?=\s*[A-Za-z])|\s+vs\.?\s+)",
        query,
        maxsplit=1,
        flags=re.I,
    )
    if len(parts) == 2 and all(len(p.strip()) > 2 for p in parts):
        candidates.extend(
            re.sub(r"^(?:对比|比较|查一下)|(?:的?对比|的?比较|的?区别)$", "", p.strip()) for p in parts
        )
    candidates.append(
        re.sub(r"叫什么名字|叫什么|是什么|有哪些|怎么样|如何|具体|目前|现在|[？?，,。]", " ", query)
    )
    output = []
    for text in candidates:
        text = compact(text).strip(" ：:，,的")
        if 2 <= len(text) <= 260 and text != query and text not in output and terms(text):
            output.append(checked_query(text))
    return output[:3]


def host(link):
    return (urlsplit(link).hostname or "").removeprefix("www.").lower().rstrip(".")


def canonical(link):
    u = urlsplit(link)
    args = tuple(
        sorted(
            (k, v)
            for k, v in parse_qsl(u.query, keep_blank_values=True)
            if not k.lower().startswith(("utm_", "fbclid", "gclid", "msclkid"))
        )
    )
    return host(link), u.path.rstrip("/"), args


def evidence(rows):
    pages = [r for r in rows if r.get("read")]
    hosts = {host(r["url"]) for r in pages}
    facts = {}
    for r in pages:
        for token in re.findall(
            r"\b(?:v?\d+\.\d+\.\d+|[a-z][a-z0-9-]{1,36}-\d{3,8}|\d{4}-\d\d-\d\d)\b",
            r["excerpt"],
            re.I | re.ASCII,
        ):
            facts.setdefault(token.lower(), set()).add(host(r["url"]))
    shared = [k for k, v in facts.items() if len(v) > 1][:4]
    return dict(pages=len(pages), hosts=len(hosts), shared=shared)


async def valid(link):
    try:
        return bool(public_url(link)) and await asyncio.wait_for(public_address(link), 2)
    except (ValueError, OSError, TimeoutError):
        return False


async def select(rows, tokens):
    merged = {}
    for r in rows:
        if not public_url(r["url"]):
            continue
        key = canonical(r["url"])
        h = host(r["url"])
        rank = min(15, r["rank"]) + min(28, score(tokens, r["title"], r.get("snippet", "") + " " + r["url"]))
        if r.get("official"):
            rank += 80
        elif h.startswith(("docs.", "developer.", "api-docs.")) or h.endswith(
            (".gov", ".gov.cn", ".edu", ".edu.cn")
        ):
            rank += 5
        if key not in merged or rank > merged[key]["rank"]:
            merged[key] = {**r, "rank": rank}
    ranked = sorted(merged.values(), key=lambda r: r["rank"], reverse=True)[:16]
    # Deduplicate DNS lookups only within one ranking pass. Each actual
    # request and redirect still passes its own public-address checks.
    origins = {}
    for row in ranked:
        u = urlsplit(row["url"])
        origins.setdefault((u.scheme, u.netloc), row["url"])
    checks = await asyncio.gather(*(valid(link) for link in origins.values()))
    allowed = dict(zip(origins, checks, strict=True))
    by_host = Counter()
    items = []
    for row in ranked:
        u = urlsplit(row["url"])
        h = host(row["url"])
        if not allowed[(u.scheme, u.netloc)] or by_host[h] >= (
            4 if h in ("github.com", "huggingface.co") else 2
        ):
            continue
        by_host[h] += 1
        items.append(row)
    # Read different hosts first. Repeated links across queries count as one page.
    seen = set()
    distinct, extra = [], []
    for r in items:
        h = host(r["url"])
        (extra if h in seen else distinct).append(r)
        seen.add(h)
    return (distinct + extra)[:5]


async def read(web, row, query):
    try:
        return await asyncio.wait_for(web.enrich(row, query), 5.5)
    except (TimeoutError, Problem, OSError, ValueError):
        return row


class Research:
    def __init__(self, home):
        self.keys = SearchKeys(home)
        self.cache = {}

    async def search(self, web, query, mode, safe, stage):
        query = checked_query(query)
        if mode not in PROVIDERS:
            raise Problem("请选择智能搜索或深度调研。")
        name = PROVIDERS[mode]
        if not self.keys.path(name).is_file():
            raise Problem(f"请在「设置 → 工具权限」添加 {name} Search 密钥。")
        deep = mode == "deep"
        if deep:
            safe = "moderate"
        stamp = (query, name, safe)
        now = time.monotonic()
        self.cache = {k: v for k, v in self.cache.items() if v[0] > now}
        if stamp in self.cache:
            stage("正在核对近期搜索结果")
            return {**self.cache[stamp][1], "cached": True}
        result = await self.collect(web, query, deep, safe, stage, name)
        # Short-lived per-instance reuse. Never persist search response bodies.
        if not result.get("issues") and not result.get("warning"):
            if len(self.cache) >= 16:
                self.cache.pop(next(iter(self.cache)))
            self.cache[stamp] = (time.monotonic() + 300, result)
        return result

    async def collect(self, web, query, deep, safe, stage, name):
        # Resolve a single provider before any outbound requests. Even expanded
        # queries must use that same provider. Only read URLs it actually returned.
        trace, issues, results = [], [], []
        pages = {}
        primary = {link.rstrip("/") for link in seeds(query)}
        alternate = expand(query)
        tokens = terms(query)

        async def lookup(q):
            try:
                async with asyncio.timeout(9):
                    return await search_api.request(self.keys, name, q, safe)
            except Problem as exc:
                issues.append(str(exc))
            except (TimeoutError, OSError, ValueError):
                issues.append(f"{name} 搜索暂时不可用。")
            return []

        async def batch(queries):
            stage(f"正在检索 · {name}")
            groups = await asyncio.gather(*(lookup(q) for q in queries))
            for q, rows in zip(queries, groups, strict=True):
                trace.append(dict(provider=name, query=q, count=len(rows)))
                for row in rows:
                    results.append(dict(row, provider=name, official=row["url"].rstrip("/") in primary))

        async def collect_pages():
            items = await select(results, tokens)
            fresh = [r for r in items if not r.get("read") and r["url"] not in pages][: 4 if deep else 2]
            if fresh:
                stage("正在阅读网页并核对来源")
                updated = await asyncio.gather(*(read(web, r, query) for r in fresh))
                for entry, doc in zip(fresh, updated, strict=True):
                    pages[entry["url"]] = doc
            unique = {}
            for item in items:
                row = pages.get(item["url"], item)
                if public_url(row["url"]):
                    unique.setdefault(canonical(row["url"]), row)
            return sorted(unique.values(), key=lambda r: bool(r.get("read")), reverse=True)

        queries = [query]
        if deep and alternate:
            queries.append(alternate.pop(0))
        await batch(queries)
        items = await collect_pages()
        quality = evidence(items)
        weak = (
            len(items) < 2 or not quality["pages"] or ((deep or MULTI.search(query)) and quality["hosts"] < 2)
        )
        if weak and alternate and not issues:
            await batch(alternate[:1])
            items = await collect_pages()
            quality = evidence(items)
        if not items:
            if issues:
                raise Problem(" ".join(dict.fromkeys(issues)))
            raise Problem(f"{name} 未找到可用的公开结果。请精简关键词或提供网址。")
        output = [
            dict(
                id=i,
                url=r["url"],
                title=r["title"][:180],
                provider=r["provider"],
                official=bool(r.get("official") and r.get("read")),
                read=bool(r.get("read")),
                excerpt=r.get("excerpt") or r.get("snippet", ""),
            )
            for i, r in enumerate(items, 1)
        ]
        result = dict(
            query=query,
            date=dt.date.today().isoformat(),
            providers=list(dict.fromkeys(r["provider"] for r in output)),
            results=output,
            searches=trace,
            check=quality,
            deep=deep,
            cached=False,
        )
        if issues:
            result["issues"] = list(dict.fromkeys(issues))
        if not quality["pages"]:
            result["warning"] = "仅取得搜索摘要，未能读取网页正文。请打开来源核对。"
        elif deep and quality["hosts"] < 2:
            result["warning"] = "只读到一个站点的正文，无法跨站核对。"
        return result
