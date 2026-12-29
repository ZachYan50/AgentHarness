"""An isolated browser per run. Return text and element references, never page code."""

from __future__ import annotations
import asyncio
import ipaddress
import shutil
import os
import socket
from pathlib import Path
from urllib.parse import urlsplit
from .common import Problem

SNAPSHOT = r"""() => {
  const visible = el => {
    const r=el.getBoundingClientRect(), s=getComputedStyle(el);
    return r.height>0 && r.width>0 && s.display!=='none' && s.visibility!=='hidden'
  };
  const nodes = Array.from(document.querySelectorAll(
    'a[href],button,input,select,textarea,[role=button],[role=link],[contenteditable=true]'
  )).filter(visible).slice(0,120);
  const controls = nodes.map((el,i)=>{
    const type = el.getAttribute('type') || el.tagName.toLowerCase()
    const label = (el.ariaLabel || el.labels?.[0]?.innerText || el.innerText || el.placeholder ||
       el.title || el.name || el.id || '').trim().slice(0,95);
    return {id:i+1, type, label, disabled:!!el.disabled,
      ...(el.tagName==='A' ? {href:el.href.slice(0,300)} : {})}
  })
  return {url:location.href.slice(0,1500), title:document.title.slice(0,250), controls,
    text:(document.body?.innerText || '').slice(0,7500), nodes}
}"""


def browser_path():
    for folder, subpath in (
        ("PROGRAMFILES(X86)", "Microsoft/Edge"),
        ("PROGRAMFILES", "Microsoft/Edge"),
        ("PROGRAMFILES", "Google/Chrome"),
        ("LOCALAPPDATA", "Google/Chrome"),
    ):
        if folder not in os.environ:
            continue
        p = (
            Path(os.environ[folder])
            / subpath
            / "Application"
            / ("msedge.exe" if "Edge" in subpath else "chrome.exe")
        )
        if p.is_file():
            return str(p)
    return shutil.which("chrome")


# The user's search preference also applies to discovered links, redirects,
# browser subresources, and source links retained in old conversations.
EXCLUDED_SITES = (
    "bing.com",
    "bing.cn",
    "bing.net",
    "baidu.com",
    "baidu.cn",
    "baidubce.com",
    "baidustatic.com",
    "bdstatic.com",
    "quark.cn",
    "quarkbrowser.com",
    "sm.cn",
)


def excluded_site(host):
    try:
        host = host.encode("idna").decode("ascii").lower().rstrip(".")
    except (AttributeError, UnicodeError):
        return True
    return any(host == domain or host.endswith("." + domain) for domain in EXCLUDED_SITES)


async def public_address(url):
    try:
        u = urlsplit(url)
        if (
            u.scheme not in ("http", "https")
            or not u.hostname
            or u.username is not None
            or excluded_site(u.hostname)
        ):
            return False
        records = await asyncio.wait_for(
            asyncio.get_running_loop().getaddrinfo(u.hostname, u.port or 443, type=socket.SOCK_STREAM), 5
        )
        addresses = [ipaddress.ip_address(record[4][0]) for record in records]
        return bool(addresses) and all(a.is_global and not a.is_multicast for a in addresses)
    except (ValueError, OSError, UnicodeError, TimeoutError):
        return False


class Browser:
    def __init__(self, headless=False):
        self.driver = self.browser = self.page = self.refs = None
        self.headless = headless
        self.last = None

    async def allowed(self, url):
        return await public_address(url)

    async def route(self, route):
        if await self.allowed(route.request.url):
            await route.continue_()
        else:
            await route.abort("blockedbyclient")

    async def start(self):
        if self.page and not self.page.is_closed():
            return
        if self.driver:
            await self.close()
        from playwright.async_api import async_playwright

        path = browser_path()
        if not path:
            raise Problem("需要已安装的 Microsoft Edge 或 Google Chrome。")
        self.driver = await async_playwright().start()
        self.browser = await self.driver.chromium.launch(
            executable_path=path,
            headless=self.headless,
            args=[
                "--no-first-run",
                "--disable-sync",
                "--disable-extensions",
                "--disable-background-networking",
            ],
            chromium_sandbox=True,
        )
        ctx = await self.browser.new_context(
            accept_downloads=False,
            service_workers="block",
            locale="zh-CN",
            viewport={"width": 1152, "height": 780},
        )
        await ctx.route("**/*", self.route)
        await ctx.route_web_socket("**/*", lambda ws: ws.close())
        self.page = await ctx.new_page()
        self.page.set_default_timeout(8000)
        ctx.on("page", lambda p: asyncio.create_task(p.close()) if p != self.page else None)

    async def snapshot(self):
        if not self.page or self.page.is_closed():
            raise Problem("请先使用 browser_open 打开网页。")
        if self.refs:
            try:
                await self.refs.dispose()
            except Exception:
                pass
        self.refs = await self.page.evaluate_handle(SNAPSHOT)
        self.last = await self.refs.evaluate("({nodes,...data}) => data")
        return self.last

    def target(self, a):
        if not self.last:
            raise Problem("请先打开并查看网页。")
        if a.get("action") in ("back", "scroll_down", "scroll_up"):
            return {"page": self.last["url"]}
        i = a.get("id", 0)
        if not (1 <= i <= len(self.last["controls"])):
            raise Problem("控件编号无效，请刷新网页快照。")
        item = self.last["controls"][i - 1]
        if item["type"].lower() in ("password", "file"):
            raise Problem("密码或上传文件需由用户在浏览器中亲自处理。")
        return {"page": self.last["url"], "target": item}

    async def run(self, name, a):
        try:
            if name == "browser_open":
                if not await self.allowed(a["url"]):
                    raise Problem("只允许访问公网 HTTP(S) 网页。")
                await self.start()
                await self.page.goto(a["url"], wait_until="domcontentloaded", timeout=25000)
            elif name == "browser_action":
                target = self.target(a)
                action = a["action"]
                if not self.page or self.page.url != target["page"]:
                    raise Problem("页面已经变化，请先重新查看。")
                if action == "back":
                    await self.page.go_back(wait_until="domcontentloaded")
                elif action.startswith("scroll"):
                    await self.page.mouse.wheel(0, 650 if action == "scroll_down" else -650)
                else:
                    handle = await self.refs.evaluate_handle("(s,i) => s.nodes[i]", a["id"] - 1)
                    el = handle.as_element()
                    if not el or not await el.is_visible():
                        raise Problem("控件已失效，请重新查看。")
                    kind = await el.evaluate("el=>el.getAttribute('type')||el.tagName.toLowerCase()")
                    if kind != target["target"]["type"] or kind.lower() in ("password", "file"):
                        raise Problem("控件类型已改变。")
                    if (
                        "href" in target["target"]
                        and await el.evaluate("el=>el.href.slice(0,300)") != target["target"]["href"]
                    ):
                        raise Problem("链接已更改，请重新确认。")
                    if action == "click":
                        await el.click()
                    elif action == "fill":
                        await el.fill(a.get("text", ""))
                    elif action == "enter":
                        await el.press("Enter")
                    elif action == "select":
                        await el.select_option(label=a.get("text", ""))
                    await handle.dispose()
            await asyncio.sleep(0.35)
            return await self.snapshot()
        except Problem:
            raise
        except Exception as e:
            raise Problem(
                f"浏览器未完成操作（{type(e).__name__}）。检查网址、网络、控件状态或重新读取页面。"
            ) from e

    async def close(self):
        try:
            if self.browser:
                await self.browser.close()
        finally:
            if self.driver:
                await self.driver.stop()
            self.driver = self.page = self.browser = self.refs = self.last = None
