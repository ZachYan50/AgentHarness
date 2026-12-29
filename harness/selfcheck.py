"""Offline package checks. Used only with --smoke in a disposable data directory."""

import asyncio
import os

from .browser import Browser
from .common import seal, unseal
from .workspace import Workspace


def check_window(hwnd):
    """Only use the app's own hidden WebView2 window. Never enumerate unrelated windows."""
    import win32process
    from .uia_worker import run_uia

    if win32process.GetWindowThreadProcessId(hwnd)[1] != os.getpid():
        return False
    return run_uia(_check_element, hwnd)


def _check_element(ui, hwnd):
    element = ui.ControlFromHandle(hwnd)
    return bool(element and element.ProcessId == os.getpid() and element.ControlTypeName)


async def verify_tools(app, hwnd):
    # Codes are preserved even in PyInstaller's windowed mode, which has no stdout.
    stage = 10
    try:
        if unseal(seal(b"offline")) != b"offline":
            return stage
        stage = 20
        from .search_api import SearchKeys, BRAVE

        sample_key = "bsk_" + "z" * 28
        state = await app.api("saveSearchKey", dict(provider=BRAVE, key=sample_key))
        if (
            not state["searchKeys"][BRAVE]
            or sample_key in str(state)
            or SearchKeys(app.db.home).get(BRAVE) != sample_key
        ):
            return stage
        await app.api("removeSearchKey", dict(provider=BRAVE))
        if app.research.keys.status()[BRAVE]:
            return stage
        stage = 11
        await app.api("sample", {})
        ident = app.db.create("smoke", app.workspace)
        ws = Workspace(app.workspace, app.db, ident)
        stats = ws.grouped("销售记录.csv", "类别", "金额")
        if stats["rows"][1:] != [["文具", 58], ["电器", 120]]:
            return stage
        stage = 12
        spec, data, prev, _, _ = ws.prepare("write_sheet", dict(path="核对.xlsx", rows=stats["rows"]))
        result, undo = ws.commit(spec, data, prev)
        if not result["verified"] or ws.sheet("核对.xlsx")["rows"][1:] != [["文具", "58"], ["电器", "120"]]:
            return stage
        ws.undo(undo)
        if ws.path("核对.xlsx").exists():
            return stage
        stage = 21
        app.db.log(ident, "user", text="简短的演示")
        tool = app.db.log(ident, "tool", name="read_text", args="{}", result="sample")
        reply = app.db.log(ident, "answer", text="结果编号 8372")
        page = await app.api("eventPage", dict(sid=ident))
        if len(page["items"]) != 3 or "result" in page["items"][1]:
            return stage
        detail = await app.api("toolDetail", dict(sid=ident, seq=tool["seq"]))
        found = await app.api("sessionPage", dict(q="编号 8372"))
        if detail.get("result") != "sample" or found["matches"][ident]["seq"] != reply["seq"]:
            return stage
        original = await app.api("messageText", dict(sid=ident, seq=reply["seq"]))
        if original != "结果编号 8372":
            return stage
        stage = 22
        sample = ws.summarize("销售记录.csv", instruction="只统计类别=文具 的金额合计")
        if sample["filter"]["matched"] != 2 or not any(float(c["sum"]) == 58 for c in sample["numeric"]):
            return stage
        stage = 16
        from .reading import LocalFiles
        from .permissions import Permissions
        from .common import Problem
        from .websearch import page_text, tls_context
        from .planner import Plan

        if not tls_context():
            return stage
        external = app.db.home.parent / "外部文件.txt"
        external.write_text("文件验收 720", encoding="utf8")
        reader = LocalFiles(ws.root)
        if reader.read(str(external))["text"] != "文件验收 720":
            return stage
        try:
            ws.prepare("write_text", dict(path=str(external), content="不可覆盖"))
            return stage
        except Problem:
            pass
        if external.read_text("utf8") != "文件验收 720":
            return stage
        stage = 17
        from pypdf import PdfReader

        if not PdfReader:
            return stage
        from .search_api import DEEPSEEK, PROVIDERS, parse

        if PROVIDERS != {"smart": BRAVE, "deep": DEEPSEEK}:
            return stage
        page = {"results": [{"title": "示例文档", "url": "https://example.org/sample"}]}
        for name, body in [(BRAVE, {"web": page}), (DEEPSEEK, page)]:
            if not parse(name, body):
                return stage
        if "验收文本" not in page_text("<article><p>验收文本</p></article>")[1]:
            return stage
        stage = 18
        p = Plan("联网搜索最新 DeepSeek 模型名称", app.available_skills(), "", "read", app.prefs)
        if p.choices() != ["web_search"] or p.primary != "research":
            return stage
        if Permissions.for_turn("chat", app.prefs).allows("read_text") or p.permissions.allows("write_text"):
            return stage
        stage = 13
        if not await asyncio.to_thread(check_window, hwnd):
            return stage
        stage = 14
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from mcp.types import TextContent

        if not all((ClientSession, StdioServerParameters, stdio_client, TextContent)):
            return stage
        stage = 15
        browser = Browser(headless=True)
        try:
            async with asyncio.timeout(32):
                await browser.start()
                await browser.page.set_content('<label>练习<input id="sample"></label>')
                await browser.snapshot()
                await browser.run("browser_action", dict(action="fill", id=1, text="通过"))
                if await browser.page.locator("#sample").input_value() != "通过":
                    return stage
        finally:
            await browser.close()
    except Exception as exc:
        print("Self-check", stage, type(exc).__name__, str(exc)[:220])
        return stage
    return 0
