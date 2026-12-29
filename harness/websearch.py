"""Permission-bound web retrieval. Only caller-supplied public text is used as a query."""

from __future__ import annotations

import asyncio
import datetime as dt
import html
import ipaddress
import json
import re
import sys
import ssl
from functools import lru_cache
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from .browser import public_address, excluded_site
from .common import Problem, clean, clip

# Official entry points help with stale or irrelevant search results. No answers are cached here.
OFFICIAL = {
    "deepseek": (
        "https://api-docs.deepseek.com/zh-cn/updates/",
        "https://api-docs.deepseek.com/updates/",
        "https://api-docs.deepseek.com/zh-cn/",
    ),
    "python": ("https://www.python.org/downloads/",),
    "pytorch": ("https://pytorch.org/",),
    "node.js": ("https://nodejs.org/zh-cn/download",),
    "llama.cpp": ("https://github.com/ggml-org/llama.cpp/releases",),
    "qwen": ("https://huggingface.co/Qwen",),
    "rust": ("https://www.rust-lang.org/",),
    "react": ("https://zh-hans.react.dev/versions",),
}
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36"
STOP = re.compile(
    r"搜一下|搜索|查一下|查一查|帮我|请问|请你|上网|网上|百度|网页|网络|联网|一下|现在|最近|最新|目前|当下|今天|今日|当前|到底|时候|具体|有关|什么|为什么|哪些|怎么|如何|在哪|多少|有没有|给出|告诉我|一下|看看|能否|名称|叫啥|名字|查询|资料|信息|链接|来源|官方|官网|发布|那个|一个|版本|内容|可以|回答|了|的|是|吗|啊|呢|我|你|在|有|和"
)
SECRET = re.compile(
    r"(?i)(?:[a-z]:[\\/]|\\\\|file:|(?:密码|密钥|验证码|口令)\s*[:：=]|[\w.-]+@[\w.-]+\.\w+|\b(?:token|password|secret|api.key|authorization)\s*[:=])"
)


def compact(s):
    return " ".join(s.split()).strip()


def checked_query(q):
    q = compact(q)
    if not q or len(q) > 260:
        raise Problem("请给出精简的公开搜索词，最多 260 字符。")
    if (
        clean(q) != q
        or SECRET.search(q)
        or re.search(r"(?<![A-Za-z0-9_./:])(?:~|\$HOME)?/(?:[^/\s]|$)", q)
        or "[密钥已隐藏]" in q
        or "[已隐藏]" in q
        or re.search(
            r"(?i)[a-z]\s*盘|我的桌面|这台电脑|我电脑|我(?:的)?工作区|引用路径|\\\\|(?:^|\s)(?:\.{1,2}|~)/|%(?:USERPROFILE|APPDATA|TEMP)%",
            q,
        )
    ):
        raise Problem("搜索词包含路径或疑似敏感信息，尚未联网。请单独给出公开关键词。")
    return q


def public_url(raw):
    """Syntax filter. Every HTTP fetch also checks DNS, including redirects."""
    try:
        u = urlsplit(html.unescape(raw.strip()))
        if (
            u.scheme not in ("http", "https")
            or not u.hostname
            or len(raw) > 2000
            or u.username is not None
            or u.port not in (None, 80, 443)
            or re.search(r"[\s\\\x00-\x1f]", raw)
            or (u.hostname.lower().rstrip(".") in {"localhost", "localhost.localdomain"})
        ):
            return ""
        host = u.hostname.casefold().rstrip(".")
        if (
            not host
            or excluded_site(host)
            or "%" in host
            or host.endswith((".localhost", ".local", ".internal", ".localdomain", ".lan", ".home.arpa"))
        ):
            return ""
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if "." not in host or re.fullmatch(r"[0-9.x]+", host):
                return ""
        else:
            if not address.is_global or address.is_multicast:
                return ""
        if clean(raw) != raw or any(value in raw for value in ("[密钥已隐藏]", "[已隐藏]")):
            return ""
        return urlunsplit((u.scheme, u.netloc, u.path or "/", u.query, ""))
    except (AttributeError, ValueError, TypeError):
        return ""


def result_url(raw):
    link = public_url(raw)
    if not link:
        return ""
    host = urlsplit(link).hostname.lower().rstrip(".")
    if any(
        host == x or host.endswith("." + x)
        for x in ("googleadservices.com", "doubleclick.net", "googlesyndication.com", "sogou.com", "so.com")
    ):
        return ""
    return link


def terms(q):
    text = STOP.sub(" ", q.lower())
    tokens = re.findall(r"[a-z][a-z0-9_.+-]{1,42}|[\u3400-\u9fff]{2,}", text)
    out = []
    for t in tokens:
        if t in (
            "what",
            "the",
            "and",
            "latest",
            "current",
            "news",
            "of",
            "site",
            "www",
            "com",
            "is",
            "web",
            "search",
            "for",
            "how",
            "new",
        ):
            continue
        if len(t) > 3 and ord(t[0]) > 127:
            out.extend(t[i : i + 2] for i in range(len(t) - 1))
        else:
            out.append(t)
    return list(dict.fromkeys(out))[:19]


def score(toks, title, other=""):
    title, other = title.lower(), other.lower()
    return sum(
        (4 if t in title else 1 if t in other else 0) * (2 if t.isascii() and len(t) > 3 else 1) for t in toks
    )


def page_text(body, query="", limit=1500):
    from bs4 import BeautifulSoup

    doc = BeautifulSoup(body, "html.parser")
    title = compact(doc.title.get_text(" ", strip=True))[:155] if doc.title else ""
    chunks = []
    if re.search(r"最新|当前|版本|下载|latest|download|release", query, re.I):
        for link in doc.select("a.button,a.download,button"):
            label = compact(link.get_text(" ", strip=True))
            if (
                len(label) <= 120
                and re.search(r"(?:download|下载).{0,45}\d+\.\d+\.\d+", label, re.I)
                and label not in chunks
            ):
                chunks.append(label)
    for tag in doc.select(
        "script,style,noscript,svg,form,aside,nav,footer,header,.sidebar,.menu,.pagination-nav"
    ):
        tag.decompose()
    main = doc.select_one("article") or doc.select_one("main") or doc.body or doc
    tokens = terms(query)
    seen = set(chunks)
    for el in main.find_all(["h1", "h2", "h3", "h4", "p", "li", "tr", "blockquote", "pre"]):
        if el.name in ("li", "blockquote") and el.find(["p", "li"]):
            continue
        line = compact(el.get_text(" ", strip=True))[:750]
        if len(line) < 3 or line in seen:
            continue
        chunks.append(line)
        seen.add(line)
        if len(chunks) > 550:
            break
    if not chunks:
        chunks = [compact(main.get_text(" ", strip=True))[:limit]]
    if query:
        recent = re.search(r"最新|现在|当前|近期|模型|版本|更新|latest|release", query, re.I)
        preview = re.search(
            r"计划|路线图|规划|测试版|预览|schedule|roadmap|beta|alpha|pre-release", query, re.I
        )

        def priority(pair):
            i, chunk = pair
            bonus = 0
            if recent:
                if not preview:
                    if re.search(
                        r"发布计划|路线图|规划|schedule|roadmap|planned|upcoming|pre-release", chunk, re.I
                    ):
                        bonus -= 16
                    elif re.search(
                        r"(?:download|下载|stable release|最新正式版).{0,40}\d+\.\d+\.\d+", chunk, re.I
                    ):
                        bonus += 16
                bonus += 4 * bool(re.search(r"更新|升级|发布|更名|上线|最新|release|latest", chunk, re.I))
                bonus += 2 * bool(re.search(r"\d+\.\d+|\b20\d\d\b", chunk))
            return score(tokens, chunk[:140], chunk[140:]) + bonus - (i / 1000)

        order = sorted(enumerate(chunks), key=priority, reverse=True)
        chosen = []
        used = 0
        for index, line in order:
            chosen.append((index, line))
            used += len(line)
            if used >= limit or len(chosen) >= 9:
                break
        chunks = [val for _, val in sorted(chosen)]
    return clean(title), clean(clip("\n".join(chunks), limit))


def seeds(q):
    if re.search(r"\bpython\b|python.{0,12}(?:文档|官方|模块)|标准库", q, re.I):
        modules = [
            m for m in re.findall("[a-z][a-z0-9_]+", q.lower()) if m in sys.stdlib_module_names and len(m) >= 3
        ]
        if modules:
            return [f"https://docs.python.org/zh-cn/3/library/{m}.html" for m in dict.fromkeys(modules)][:2]
    if not re.search(r"最新|近期|当前|现在|版本|模型|发布|升级|latest|release|下载", q, re.I):
        return []
    lower = q.lower().replace("deep seek", "deepseek").replace("深度求索", "deepseek")
    for k, urls in OFFICIAL.items():
        if re.search(r"(?<![a-z])" + re.escape(k) + r"(?![a-z])", lower):
            return list(urls)
    return []


@lru_cache(maxsize=1)
def tls_context():
    import certifi

    return ssl.create_default_context(cafile=certifi.where())


class WebSearch:
    """Search using the selected provider. Read source pages with a separate, stateless HTTP client."""

    def __init__(self, research=None, mode="smart", safe="moderate", stage=None):
        self.research = research
        self.mode = mode
        self.safe = safe
        self.stage = stage or (lambda _: None)
        self.timeout = 10

    async def search(self, query):
        if self.research is None:
            raise Problem("请在设置的工具权限中配置所选搜索服务。")
        return await self.research.search(self, query, self.mode, self.safe, self.stage)

    async def fetch(self, url):
        url = public_url(url)
        async with (
            asyncio.timeout(self.timeout),
            httpx.AsyncClient(
                verify=tls_context(),
                headers={
                    "User-Agent": UA,
                    "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.7",
                    "Accept": "text/html,application/xhtml+xml,text/plain",
                },
                timeout=httpx.Timeout(8, connect=5),
                follow_redirects=False,
            ) as c,
        ):
            for _ in range(5):
                if not url or clean(url) != url or not await public_address(url):
                    raise Problem("只允许读取公开网页，不能访问本机、内网或含凭据的地址。")
                async with c.stream("GET", url) as res:
                    c.cookies.clear()
                    if res.is_redirect:
                        url = public_url(urljoin(str(res.url), res.headers["location"]))
                        continue
                    if res.status_code != 200:
                        raise Problem(f"网页返回 HTTP {res.status_code}。")
                    mime = res.headers.get("content-type", "text/html").lower()
                    if not any(
                        s in mime for s in ("text/html", "text/plain", "application/xhtml+xml", "text/markdown")
                    ):
                        raise Problem("网页不是可读取的文字或 HTML 内容。")
                    data = bytearray()
                    async for part in res.aiter_bytes(65536):
                        data.extend(part)
                        if len(data) >= 2_500_000:
                            break
                    try:
                        body = data.decode(res.charset_encoding or "utf-8")
                    except (LookupError, UnicodeError):
                        body = data.decode("gb18030", errors="replace")
                    return str(res.url), body
        raise Problem("网页重定向过多。")

    async def read(self, url, query="", *, limit=3800):
        try:
            page, body = await self.fetch(url)
        except (httpx.HTTPError, OSError, TimeoutError, KeyError, ValueError) as exc:
            raise Problem("网页访问失败。请检查网址和网络。") from exc
        title, content = await asyncio.to_thread(page_text, body, query, limit)
        if len(content) < 16 or re.search("安全验证|访问验证|请输入验证码|just a moment|captcha", title, re.I):
            raise Problem("无法读取此页正文，可能需要登录或网站验证。")
        return dict(title=title or urlsplit(page).hostname, url=page, excerpt=content, read=True)

    async def compare(self, urls):
        pages = await asyncio.gather(*(self.read(url, limit=1550) for url in urls), return_exceptions=True)
        results = []
        errors = []
        for link, page in zip(urls, pages, strict=True):
            if isinstance(page, dict):
                results.append(dict(page, id=len(results) + 1, provider="指定网页"))
            else:
                errors.append(dict(url=link, error=clip(str(page), 180)))
        if not results:
            raise Problem("未能读取提供的页面，请确认网址公开可访问。")
        return dict(date=dt.date.today().isoformat(), results=results, errors=errors)

    async def enrich(self, row, q):
        try:
            from_page = await self.read(row["url"], q, limit=1050 if row.get("official") else 680)
            if row.get("official") and urlsplit(from_page["url"]).hostname != urlsplit(row["url"]).hostname:
                return row
            tokens = terms(q)
            if tokens and not score(tokens, from_page["title"], from_page["excerpt"]):
                return row
            return {**row, **from_page}
        except (Problem, ValueError, OSError):
            return row


BUILD_ID = re.compile(
    r"(?<![\w-])([a-zA-Z][a-zA-Z0-9]{1,32}(?:-[a-zA-Z0-9]+(?:\.\d+)*?){2,}-[0-9]{3,8})(?![a-zA-Z0-9-])",
    re.ASCII,
)


def explicit_build(question, results):
    """Use an exact string from a verified first-party release statement, never a bare date."""
    if not re.search(r"最新|目前|当前|现有|现在|latest|current", question, re.I):
        return None
    if not re.search(
        r"型号|模型名|版本号|完整名称|最新版本|叫什么|什么模型|最新模型|model name|version", question, re.I
    ):
        return None
    if re.search(
        r"交叉验证|多源检索|深入研究|深入调研|深度调研|深度研究|对比|比较|同时|历[史代]|日期|之前|旧版|不同|前一|多个|全部|列表|分别|详情|介绍|何时|时间|价格|报告|保存|写入|导出|说明|改进|变化|差异|亮点|优势|应用|讲解|理由|参数|部署|用途|如何|怎么|哪天|支持|总结|翻译|性能|评测|分析|写成|区分|区别|一段|多少钱|哪些|怎么样|帮我写|摘要|原因|能力|新特性|特征|发布日|证据原文|其他|功能|支持|特点|差别|区别|为什么|原理|性能|[和及与].{0,8}(?:版本|模型)|compare|history|list|details",
        question,
        re.I,
    ):
        return None
    tokens = [
        word
        for word in re.findall(r"[a-z][a-z0-9]{1,32}", question.lower(), re.ASCII)
        if word
        not in {
            "latest",
            "current",
            "model",
            "version",
            "full",
            "name",
            "the",
            "what",
            "is",
            "of",
            "search",
            "web",
            "please",
            "for",
            "official",
            "api",
            "build",
            "id",
        }
    ]
    matches = {}
    for row in results:
        if not row.get("read") or not (row.get("official") or row.get("provider") == "官网"):
            continue
        evidence = row.get("excerpt", "")
        if (
            tokens == ["python"]
            and row.get("url", "").rstrip("/") == "https://www.python.org/downloads"
            and not re.search(
                r"\d|候选|计划|预览|测试版|开发版|路线图|深度|交叉|beta|alpha|schedule|pre-release",
                question,
                re.I,
            )
        ):
            for version in re.findall(r"(?im)^Download (Python \d+\.\d+\.\d+)\s*$", evidence):
                matches.setdefault(version, row.get("id", 1))
        for m in BUILD_ID.finditer(evidence):
            exact = m[1]
            words = re.findall(r"[a-z0-9]+", exact.lower(), re.ASCII)
            if not all(token in words for token in tokens):
                continue
            lead = evidence[max(0, m.start() - 45) : m.start()]
            if not re.search(
                r"(?:最新(?:版本|型号|模型|发布|更新)(?:号)?|(?:现已|目前|当前|已正式).{0,10}(?:升级|更新|迭代|切换|发布)|latest (?:release|build|version)|current version)(?:为|是|至|到|称为|为最新版本| is)?[\s:：、\x60「“]*$",
                lead,
                re.I,
            ) or re.search(
                r"不是|并非|测试样例|示例|曾经|旧版本|此前|历史|原来|not the", lead.split("。")[-1], re.I
            ):
                continue
            matches.setdefault(exact, row.get("id", 1))
    return next(iter(matches.items())) if len(matches) == 1 else None


def grounded_links(text, results):
    """Only let the model attribute a hyperlink or a citation to a source received this turn."""
    valid = {public_url(r.get("url", "")) for r in results} - {""}

    # Keep the exact recorded destination when a model omits a final slash.
    def resolve(value):
        link = public_url(value)
        if link in valid:
            return value
        if link and not urlsplit(link).query and link + "/" in valid:
            return link + "/"
        return ""

    numbers = {str(r["id"]) for r in results if "id" in r}
    if not valid:
        return text

    def markdown(m):
        if link := resolve(m[2]):
            return f"[{m[1]}]({link})"
        return "（链接未核实，已省略）"

    def raw(m):
        target = m[0].rstrip(".,;!?")
        return (resolve(target) or "（链接未核实，已省略）") + m[0][len(target) :]

    text = re.sub(r"\[([^\]\n]{1,256})\]\((https?://[^)\s]+)\)", markdown, text, flags=re.I)
    text = re.sub(r"""https?://[^\s<>\[\]\x60"')，。；、！？）》」”]+""", raw, text, flags=re.I)
    text = re.sub(r"(?<![A-Za-z0-9_\]\)])\[(\d{1,3})\](?!\()", lambda m: m[0] if m[1] in numbers else "", text)
    return text


def passages(raw, budget=0):
    """Fit primary passages, identifiers and provenance into a small context."""
    result = json.loads(raw)
    brief = bool(
        re.search(r"名称|模型名|版本号|最新版本|叫什么|什么版本|发布时间|发布日期", result.get("query", ""))
    )
    total = ((850, 600, 400) if brief else (3400, 1600, 700))[budget]
    text = "检索日期 " + result.get("date", dt.date.today().isoformat()) + "\n"
    if check := result.get("check"):
        text += f"已读 {check['hosts']} 个站点的 {check['pages']} 页。优先引用第一方资料，计划和预览版不算正式发布。冲突请列出差异，按 [序号] 引用。\n"
        if check["shared"]:
            text += "多站出现的标识或日期（核对含义） " + "、".join(check["shared"]) + "\n"
    if exact := explicit_build(result.get("query", ""), result["results"]):
        text += f"官网原文中的完整标识 [{exact[1]}] {exact[0]}\n"
    for r in result["results"][: 2 if brief else 4 if not budget else 2]:
        quote = r["excerpt"]
        if not quote:
            continue
        size = min(
            total - len(text),
            (345 if brief else len(quote) if len(result["results"]) == 1 else 580 if r["id"] == 1 else 425),
        )
        if total - len(text) < 65:
            break
        evidence = "网页正文" if r["read"] else "搜索摘要"
        text += f"[{r['id']}] {r['title']} · {urlsplit(r['url']).hostname} · {evidence}\n{quote[:size]}\n"
    if result.get("warning"):
        text += "\n" + result["warning"] + "不能把没有核对过的资料说成官网原文。"
    if result.get("errors"):
        text += "无法获取的页面：" + str(len(result["errors"])) + " 个。请说明部分资料缺失。"
    return text


def validate_answer(text, question, results):
    """Restore split identifiers only when supported by a literal primary passage."""
    if not results:
        return text
    text = grounded_links(text, results)
    if exact := explicit_build(question, results):
        return f"{exact[0]} [{exact[1]}]"
    material = "\n".join(r.get("title", "") + " " + r.get("excerpt", "") for r in results)
    versions = re.findall(r"(?<![a-zA-Z0-9./])v?(\d{1,3}\.\d{1,3}\.\d{1,4})(?![\d.]\d)", text, re.I)
    unknown = [v for v in dict.fromkeys(versions) if v not in material and v not in question]
    if unknown and re.search(r"版本|version|release", text, re.I):
        text += "\n\n以下版本号未在本次网页摘录中找到，请核对原文：" + "、".join(unknown[:4]) + "。"
    first = results[0]
    evidence = first["excerpt"]
    if not first["read"] or not re.search(
        "型号|模型|版本|名称|叫什么|最新|release|version|model", question, re.I
    ):
        return text
    ids = BUILD_ID.findall(evidence)
    if not ids:
        return text

    def normalize(value):
        return re.sub("[^a-z0-9.]", "", value.casefold())

    normalized = normalize(text)
    for exact in ids:
        base, _, tail = exact.rpartition("-")
        if not (normalize(base) in normalized and tail in text):
            continue
        if re.search(
            "只(?:告诉我|返回|输出|需要|回答|要|给|提供)|仅(?:需|告诉|返回|输出|要|给)", question
        ) and not re.search("另外|多个|对比|区别|列表|详细|什么时间|何时|原因|介绍", question):
            return f"{exact} [{first.get('id', 1)}]"
        if exact not in text:
            alternate = r"[-\s]+".join(re.escape(token) for token in base.split("-"))
            text = re.sub(
                alternate + r"(?:[-\s]+" + re.escape(tail) + r")?(?![-a-z0-9])",
                exact,
                text,
                count=1,
                flags=re.I,
            )
        if exact not in text:
            text += f"\n\n原文中的完整名称为 {exact} [{first.get('id', 1)}]。"
        break
    return text
