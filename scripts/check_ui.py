"""Exercise the bundled desktop document through a temporary bridge and a disposable workspace."""

import asyncio
from pathlib import Path
import sys
import tempfile
from playwright.async_api import async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import page_html
from harness.browser import browser_path
from harness.service import Service
from harness.models import MODEL_DIR
from harness.inference import Prediction
from scripts.evaluate import FixtureFiles
import harness.agent as agent


class Stub:
    def __init__(self, engine):
        self.engine = engine
        self.ready = False
        self.loaded = None
        self.last_use = 0
        self.turns = 0

    def status(self):
        return {
            **self.engine.status(),
            "available": True,
            "loaded": self.loaded,
            "ready": self.ready,
            "loading": False,
            "backend": "cpu" if self.ready else None,
        }

    async def load(self, model, prefs):
        self.loaded = model["id"]
        self.ready = True
        self.turns = 0

    async def close(self):
        self.ready = False
        self.loaded = None

    async def count(self, *args):
        return 150

    async def generate(self, messages, **kw):
        self.turns += 1
        if any("示例资料" in str(m["content"]) or "web_search" in str(m["content"]) for m in messages):
            return Prediction("搜索得到公开示例资料 [1]。", 125, 15, 6, 2)
        if any("取件号" in str(m["content"]) for m in messages):
            return Prediction("MINT-537", 125, 15, 6, 2)
        await asyncio.sleep(0.7)
        text = (
            '{"tool":"write_text","path":"result.txt","content":"测试内容"}'
            if self.turns == 1
            else '{"tool":"finish","answer":"已验证 result.txt。"}'
        )
        return Prediction(text, 132, 25, 6.2, 4.1)


async def check_history(svc, page, work):
    """Real bridge, old session outside sidebar, concurrent navigation, paging and lazy tool details."""
    db = svc.db
    db.db.execute("BEGIN")
    early = db.create("时间线校验", work)
    for idx in range(87):
        key = f"r{idx}"
        db.log(early, "user", text=f"查询编号 {idx}", turn=key)
        db.log(early, "usage", inputs=12, outputs=8, elapsed=0.5, turn=key)
        db.log(
            early,
            "tool",
            label="读取资料",
            name="read_text",
            turn=key,
            args='{"path":"monthly.csv"}',
            result=f"独立验证 {idx}",
            ok=True,
            ms=4,
        )
        db.log(early, "answer", text=f"完成分析 {idx}", turn=key)
    for idx in range(60):
        db.create(f"测试空会话 {idx}", work)
    db.db.execute("UPDATE sessions SET updated=1 WHERE id=?", (early,))
    db.db.execute("COMMIT")
    await page.keyboard.press("Control+k")
    field = page.get_by_placeholder("输入标题或对话关键词")
    await field.wait_for()
    await page.get_by_role("button", name="加载更多会话").click()
    await page.locator(".search-list").get_by_text("时间线校验", exact=True).wait_for()
    await field.fill("不存在的词")
    await field.fill("完成分析 86")
    await page.wait_for_function("document.querySelectorAll('.search-list .search-result').length === 1")
    await page.locator(".search-excerpt button mark").filter(has_text="完成分析 86").wait_for()
    assert not await page.locator(".search-original").count()
    await page.get_by_title("展开原文").click()
    await page.locator(".search-original mark").filter(has_text="完成分析 86").wait_for()
    await page.get_by_title("收起原文").click()
    await page.locator(".search-list").get_by_text("时间线校验", exact=True).click()
    await page.locator(".crumb").get_by_text("时间线校验", exact=True).wait_for()
    await page.get_by_text("完成分析 86", exact=True).wait_for()
    assert await page.locator(".answer").count() < 87
    assert await page.locator(".tool-detail").count() == 0
    final_card = page.locator(".tool-entry").last
    await final_card.locator("summary").click()
    await final_card.get_by_text("独立验证 86", exact=True).wait_for()
    await final_card.locator("summary").click()
    await page.get_by_role("button", name="执行记录").click()
    await page.locator(".inspect .summary").get_by_text("87 次操作").wait_for()
    await page.get_by_role("button", name="关闭记录").click()
    first = await page.locator(".user-entry > div").first.inner_text()
    await page.locator(".feed").evaluate("el=>el.scrollTop=0")
    await page.wait_for_function("document.querySelector('.feed').scrollTop < 2")
    marker = page.get_by_text(first, exact=True)
    top = await marker.evaluate("el=>el.getBoundingClientRect().top")
    await page.get_by_role("button", name="加载更早的消息").click()
    await page.wait_for_function("document.querySelectorAll('.answer').length>16")
    moved = await marker.evaluate("el=>el.getBoundingClientRect().top")
    assert abs(moved - top) < 5, (moved, top)
    for _ in range(8):
        btn = page.get_by_role("button", name="加载更早的消息")
        if not await btn.count():
            break
        await btn.click()
        await page.wait_for_function("!document.querySelector('.thread button.more-records:disabled')")
    assert await page.locator(".answer").count() == 87
    assert await page.locator(".tool-entry").count() == 87
    await page.get_by_text("完成分析 0", exact=True).wait_for()
    await page.get_by_role("button", name="回到最新", exact=True).click()
    await page.wait_for_function(
        "(()=>{const f=document.querySelector('.feed');return f.scrollHeight-f.scrollTop-f.clientHeight<2})()"
    )
    editor = page.get_by_label("任务描述")
    await editor.fill("D:/data/report.csv")
    await editor.press("Escape")
    assert await editor.input_value() == "D:/data/report.csv" and not await page.locator(".slash").count()
    await page.locator(".new").click()
    assert not await editor.input_value()
    await page.keyboard.press("Control+k")
    await page.get_by_placeholder("输入标题或对话关键词").fill("时间线校验")
    await page.locator(".search-list").get_by_text("时间线校验", exact=True).click()
    await page.get_by_text("完成分析 86", exact=True).wait_for()
    assert await editor.input_value() == "D:/data/report.csv"
    # An archived session can be absent from the first 50 after each edit.
    menu = page.locator(".session.on").get_by_role("button", name="会话操作")
    await menu.click()
    await page.get_by_text("重命名", exact=True).click()
    await page.locator("input:focus").fill("已更新历史会话")
    await page.get_by_role("button", name="保存", exact=True).click()
    await page.locator(".crumb").get_by_text("已更新历史会话", exact=True).wait_for()
    for label in ("置顶", "取消置顶"):
        await menu.click()
        await page.get_by_text(label, exact=True).click()
    await page.locator(".session.on [title='已更新历史会话']").wait_for()
    await page.locator(".new").click()
    await page.locator(".session-main").first.click()
    await page.locator(".new").click()
    await page.get_by_label("任务描述").wait_for()
    assert not await page.locator(".thread .answer").count()
    print("HISTORY PASS", flush=True)


async def run(real):
    dest = Path(".test-run/ui")
    await asyncio.to_thread(dest.mkdir, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ah_preview_") as tmp:
        root = Path(tmp)
        work = root / "Workspace"
        empty = "--empty" in sys.argv
        models = MODEL_DIR
        if not real:
            from tests.test_hub import tiny_gguf

            models = root / "fixtures"
            models.mkdir()
            (models / "Demo-1.5B-Q4_K_M.gguf").write_bytes(tiny_gguf("1.5B", "示例模型"))
        elif not next(models.glob("*.gguf"), None):
            raise SystemExit("--real 要求先在项目的 models 目录放入可运行的 GGUF。")
        if real and "--live" in sys.argv:
            import os
            from harness.search_api import BRAVE, SearchKeys

            token = os.environ.pop("AGENTHARNESS_TEST_BRAVE_KEY", "")
            if not token:
                raise SystemExit("--live 需要单独设置 AGENTHARNESS_TEST_BRAVE_KEY。")
            (root / "data").mkdir()
            SearchKeys(root / "data").save(BRAVE, token)
            del token
        svc = Service(root / "data", root / "empty" if empty else models, work)
        if empty:
            local = next(models.glob("*.gguf"))

            def pick(kind, folder):
                assert kind == "model"
                return str(local)

            svc.pick = pick
        agent.LocalFiles = FixtureFiles
        attached = root / "测试 文件.txt"
        attached.write_text("取件号为 MINT-537。", encoding="utf8")
        if not real:
            svc.engine = Stub(svc.engine)

            async def example(self, query):
                if "西湖十景" in query:
                    from harness.common import Problem

                    raise Problem("Brave 测试服务不可用")
                return {
                    "results": [
                        {
                            "url": "https://example.com/",
                            "id": 1,
                            "provider": "示例",
                            "read": True,
                            "title": "示例资料",
                            "excerpt": "这是一个测试用的公开网页。",
                        }
                    ]
                }

            agent.WebSearch.search = example
        clicked = []

        async def call(method, data):
            if method == "reference":
                return {"ok": True, "value": str(root if data.get("folder") else attached)}
            if method == "source":
                clicked.append(svc.db.source(data["sid"], data["seq"], data["number"]))
                return {"ok": True, "value": True}
            if method == "windows":
                return {"ok": True, "value": [{"id": "fixture", "title": "体验用窗口", "pid": 1234}]}
            try:
                value = await svc.api(method, data)
                if method in ("state", "pulse") and not real and not empty:
                    value["memory"]["free"] = 620 * 1024 * 1024
                return {"ok": True, "value": value}
            except Exception as e:
                print("Bridge", type(e).__name__, str(e), flush=True)
                return {"ok": False, "error": str(e)}

        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(executable_path=browser_path(), headless=True)
                page = await browser.new_page(viewport={"width": 1230, "height": 790})
                page.set_default_timeout(12000)
                errors = []
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.on(
                    "console", lambda msg: print("console", msg.text[:160]) if msg.type == "error" else None
                )
                await page.expose_function("rpc", call)
                await page.evaluate("window.pywebview={api:{rpc:window.rpc}}")
                await page.set_content(page_html())
                await page.wait_for_selector("[data-application]")

                async def capture(name):
                    await page.wait_for_timeout(260)
                    await page.screenshot(path=dest / (name + ".png"))

                async def click(label):
                    await page.get_by_role("button", name=label, exact=True).first.click()

                if empty:
                    await capture("empty")
                    await click("导入本地模型")
                    await click("选择 .gguf 文件")
                    await page.get_by_text("首次使用时自动加载", exact=True).wait_for()
                    assert svc.library.selected["path"] == str(local.resolve())
                    assert not (svc.library.folder / local.name).exists()
                    await page.locator(".new").click()
                mark = page.locator(".brand img")
                await mark.wait_for()
                await mark.evaluate("el => el.decode()")
                assert await mark.evaluate(
                    "el => el.naturalWidth === 256 && el.naturalHeight === 256 && el.src.startsWith('data:image/svg+xml')"
                )
                await capture("home" + ("-import" if empty else ""))
                if not real and not empty and len(svc.library.items) > 1:
                    old = svc.library.selected["id"]
                    await page.locator(".memory-hint button").click()
                    await page.get_by_text(
                        "已选择 " + next(x["name"] for x in svc.library.items if x["id"] != old), exact=True
                    ).wait_for()
                    assert old != svc.library.selected["id"]
                await page.set_viewport_size({"width": 850, "height": 600})
                await capture("small")
                await page.set_viewport_size({"width": 1230, "height": 790})
                await click("本地模型")
                await capture("models")
                if not real:
                    from harness.market import API

                    market_queries = []

                    async def fixture(url, params=None, *, readme=False):
                        market_queries.append(url)
                        if readme:
                            return ["Example card"], False
                        row = dict(
                            id="example/Model-3B-Instruct-GGUF",
                            tags=["zh", "gguf", "license:mit"],
                            pipeline_tag="text-generation",
                            sha="a" * 40,
                            downloads=3456,
                            likes=80,
                            siblings=[
                                dict(rfilename="Model-Q4_K_M.gguf", size=1000000000, lfs={"sha256": "b" * 64}),
                                dict(
                                    rfilename="sub/Model-Q8_0.gguf", size=1600000000, lfs={"sha256": "c" * 64}
                                ),
                            ],
                        )
                        return ([row] if url == API else row), ""

                    svc.market.request = fixture
                    await click("逛模型商店")
                    await page.locator(".shop-item").first.wait_for()
                    await click("怎么选模型？")
                    await page.locator(".shop-guide").wait_for()
                    await click("关闭指南")
                    await click("收藏模型")
                    await page.locator(".shop-save.saved").first.wait_for()
                    await page.get_by_role("button", name="我的收藏").click()
                    search = page.get_by_label("搜索模型", exact=True)
                    await search.fill("仅在收藏夹内搜索")
                    await search.press("Enter")
                    await page.get_by_role("button", name="浏览全站").wait_for()
                    assert market_queries == [API]
                    await click("浏览全站")
                    await click("只看 GGUF")
                    await click("Model-3B-Instruct-GGUF")
                    await page.get_by_role("dialog", name="模型详情").wait_for()
                    assert "Q4_K_M" in await page.get_by_label("下载版本").inner_text()
                    await page.get_by_role("button", name="下载并导入").wait_for()
                    await click("作者说明")
                    await page.get_by_text("Example card", exact=True).wait_for()
                    await click("关闭详情")
                    await search.fill(
                        "https://huggingface.co/example/Model-3B-Instruct-GGUF/resolve/main/sub/Model-Q8_0.gguf?download=true"
                    )
                    await search.press("Enter")
                    await page.locator(".shop-choice").wait_for()
                    assert "Q8_0" in await page.locator(".shop-choice option:checked").inner_text()
                    await click("关闭详情")
                    await page.locator(".shop-heading button").click()
                    await page.locator(".model-card").first.wait_for()
                if len(svc.library.items) > 1:
                    selected = svc.library.selected["id"]
                    await click("选择")
                    await page.wait_for_timeout(280)
                    assert selected != svc.library.selected["id"]
                    await click("选择")
                    await page.wait_for_timeout(280)
                    assert selected == svc.library.selected["id"]
                await click("技能库")
                await capture("skills")
                await click("设置")
                await click("深色")
                await capture("settings")
                if not real:
                    from harness import __version__

                    assert await page.locator(".version").first.inner_text() == "v" + __version__
                    await click("工具权限")
                    mode = page.get_by_label("检索方式", exact=True)
                    assert await mode.locator("option").all_text_contents() == ["智能搜索", "深度调研"]
                    assert await mode.input_value() == "smart"
                    await click("配置 Brave")
                    await page.get_by_label("搜索密钥", exact=True).fill("bsk_" + "y" * 32)
                    await click("加密保存")
                    await page.get_by_label("Brave 内容过滤", exact=True).select_option("strict")
                    await page.wait_for_timeout(400)
                    assert svc.prefs["braveSafe"] == "strict"
                    await capture("smart-search")
                    await mode.select_option("deep")
                    await page.wait_for_timeout(400)
                    assert svc.prefs["searchMode"] == "deep"
                    assert not await page.get_by_label("Brave 内容过滤", exact=True).count()
                    await page.get_by_text("请在下方添加 DeepSeek Search 密钥。", exact=True).wait_for()
                    await click("配置 DeepSeek")
                    await page.get_by_label("搜索密钥", exact=True).fill("sk-" + "x" * 32)
                    await click("加密保存")
                    await page.get_by_text("仅用 DeepSeek 搜索", exact=False).first.wait_for()
                    await capture("deep-search")
                    await mode.select_option("smart")
                    await page.wait_for_timeout(400)
                    assert svc.prefs["searchMode"] == "smart"
                    for name in ("DeepSeek", "Brave"):
                        await page.get_by_title("移除 " + name + " 密钥").click()
                        await click("确认移除")
                        await page.wait_for_timeout(400)
                        assert not svc.research.keys.status()[name]
                    await click("通用")
                await page.locator(".new").click()
                await page.locator(".toast").wait_for(state="hidden", timeout=8000)
                await capture("dark")
                area = page.get_by_label("任务描述")

                async def switch(label):
                    await click("执行权限")
                    rows = page.locator(".mode-select .menu-row")
                    assert await rows.count() == 3
                    assert all(
                        [
                            (await rows.nth(i).inner_text()).startswith(word)
                            for i, word in enumerate(("聊天", "只读", "工作区内修改"))
                        ]
                    )
                    await rows.filter(has_text=label).first.click()
                    await page.wait_for_function(
                        "label=>document.querySelector('.mode-select .pop-trigger').innerText.trim()===label",
                        arg=label,
                    )

                await switch("聊天")
                await capture("chat-mode")
                assert "翻译文字" in await page.locator(".quick").inner_text()
                await click("技能库")
                await page.locator(".skill-reason").first.wait_for()
                assert "「聊天」下可自动选用 5 项" in await page.locator(".page-title").inner_text()
                assert await page.locator(".skill-reason").count() == 4
                assert (
                    "需切到只读" in await page.locator(".skill-card").filter(has_text="网页调研").inner_text()
                )
                await capture("chat-skills")
                await (
                    page.locator(".skill-card")
                    .filter(has_text="表格分析")
                    .get_by_role("button", name="使用技能")
                    .click()
                )
                assert "贴" in await area.input_value() and "工作区" not in await area.input_value()
                await page.locator(".new").click()
                await click("添加上下文")
                assert "本机文件" not in await page.locator(".plus .popup").inner_text()
                await page.keyboard.press("Escape")
                await area.fill("请联网搜索最新 DeepSeek 模型名称，给出完整型号，附上官网来源。")
                await click("发送任务")
                await page.locator(".suggest").wait_for()
                assert not await page.locator(".tool-entry").count()
                await page.locator(".suggest").click()
                await page.wait_for_function("document.querySelector('textarea').value.includes('DeepSeek')")
                assert svc.prefs["mode"] == "read"
                if not real or "--live" in sys.argv:
                    await click("发送任务")
                    await page.locator(".source-link").first.wait_for(timeout=150000)
                    await page.locator(".source-link").first.click()
                    await page.wait_for_timeout(350)
                    assert clicked and clicked[0].startswith("https://")
                    if real:
                        answer = await page.locator(".answer").last.inner_text()
                        assert "DeepSeek" in answer and "无法联网" not in answer and "无法访问" not in answer
                        print("WEB PASS", clicked[0], flush=True)
                    assert "网页检索" in await page.locator(".tool-entry").first.inner_text()
                    await page.set_viewport_size({"width": 1360, "height": 1080})
                    await capture("web")
                    if not real:
                        await area.fill("联网搜索 西湖十景")
                        await click("发送任务")
                        await (
                            page.locator(".answer")
                            .last.get_by_text("Brave 测试服务不可用", exact=False)
                            .wait_for()
                        )
                        assert svc.prefs["searchMode"] == "smart" and not svc.active
                        assert not await page.locator(".answer").last.locator(".suggest").count()
                        assert not await page.locator(".approval").count()
                        await area.fill("")
                await click("执行权限")
                await capture("modes")
                await page.keyboard.press("Escape")
                await page.set_viewport_size({"width": 1230, "height": 790})
                await page.locator(".new").click()
                await click("技能库")
                assert "「只读」下可自动选用 9 项" in await page.locator(".page-title").inner_text()
                assert await page.locator(".skill-reason").count() == 0
                await page.locator(".new").click()
                await click("添加上下文")
                await capture("plus")
                await click("选择本机文件")
                await page.locator(".chips button").first.wait_for()
                await area.fill("请读取引用文件，告诉我取件号。")
                await click("发送任务")
                await page.locator(".answer").first.wait_for(timeout=120000)
                assert "MINT-537" in await page.locator(".answer").first.inner_text()
                await page.locator(".new").click()
                await switch("工作区内修改")
                if real and "--live" in sys.argv and "--report" in sys.argv:
                    # Public documentation only. Limit this approval to a new file in the temp workspace.
                    out = work / "调研.md"
                    await area.fill(
                        "联网搜索 Python 标准库 pathlib 文档，写一份简短的报告，介绍 Path 的用途，保存为 调研.md，附上来源。"
                    )
                    await click("发送任务")
                    await page.locator(".approval,.answer").first.wait_for(timeout=220000)
                    assert svc.runner and svc.runner.live["pending"], await page.locator(
                        ".answer"
                    ).first.inner_text()
                    pending = svc.runner.live["pending"]
                    assert pending["name"] == "write_text" and pending["args"]["path"] == out.name
                    assert Path(pending["target"]["workspace"]) == work and not out.exists()
                    source_urls = [row["url"] for row in svc.runner.sources]
                    content = pending["args"]["content"]
                    assert (
                        source_urls
                        and source_urls[0] in content
                        and "path" in content.split("参考来源")[0].lower()
                    )
                    assert {g["id"] for g in svc.runner.plan.selected} == {"research", "report"}
                    await click("仅允许这一次")
                    await page.locator(".answer").first.wait_for(timeout=150000)
                    assert out.read_text(encoding="utf-8").strip() == content.strip()
                    await page.set_viewport_size({"width": 1320, "height": 950})
                    await capture("web-report")
                    await page.set_viewport_size({"width": 1230, "height": 790})
                    await click("执行记录")
                    await click("撤销")
                    await click("撤销更改")
                    await page.get_by_text("已撤销", exact=True).first.wait_for()
                    assert not out.exists()
                    print("REPORT PASS", len(source_urls), "sources", flush=True)
                    await page.locator(".new").click()
                await click("添加上下文")
                await page.get_by_role("button", name="本轮系统工具").first.click()
                await click("仅本轮启用")
                await page.locator(".system-chip").wait_for()
                await switch("只读")
                assert not await page.locator(".system-chip").count()
                await switch("工作区内修改")
                await click("设置")
                await click("工具权限")
                await capture("tools")
                await click("通用")
                await click("浅色")
                await page.locator(".new").click()
                area = page.get_by_label("任务描述")
                await click("试用示例")
                await click("创建示例")
                await page.wait_for_function(
                    "document.querySelector('textarea').value.includes('销售记录.csv')"
                )
                assert (svc.workspace / "销售记录.csv").exists()
                if real and "--sample" in sys.argv:
                    await click("发送任务")
                    await page.locator(".answer").first.wait_for(timeout=180000)
                    assert "49.50 + 120.00 + 8.50 = 178.00" in (
                        await page.locator(".answer").first.inner_text()
                    )
                    await area.fill("把 销售记录.csv 按类别分组，统计金额合计，保存为 分类汇总.xlsx。")
                    await click("发送任务")
                    await page.locator(".approval").wait_for(timeout=180000)
                    assert not (svc.workspace / "分类汇总.xlsx").exists()
                    assert svc.runner.live["pending"]["args"]["rows"][1:] == [["文具", 58], ["电器", 120]]
                    await capture("sample-approval")
                    await click("仅允许这一次")
                    await page.locator(".answer").nth(1).wait_for(timeout=180000)
                    from openpyxl import load_workbook

                    book = load_workbook(svc.workspace / "分类汇总.xlsx", read_only=True, data_only=True)
                    try:
                        assert list(book.active.values)[1:] == [("文具", 58), ("电器", 120)]
                    finally:
                        book.close()
                    await page.set_viewport_size({"width": 1320, "height": 1110})
                    await capture("sample-result")
                    await page.set_viewport_size({"width": 1230, "height": 790})
                    print("SAMPLE PASS", svc.library.selected["name"])
                await click("工作区")
                await click("回到默认工作区")
                await page.wait_for_function("document.querySelector('textarea').value === ''")
                await click("添加上下文")
                await page.get_by_role("button", name="指定窗口").first.click()
                await page.get_by_role("button", name="体验用窗口").first.click()
                await page.get_by_text("仅此窗口 · 体验用窗口").wait_for()
                assert not svc.targets
                await click("移除指定窗口")
                await area.fill("/data")
                await area.press("Enter")
                await page.locator(".chips").wait_for()
                await page.locator(".chips button").click()
                await area.fill("新建 result.txt 文件，内容为「测试内容」。")
                await click("发送任务")
                await page.locator(".approval").wait_for(timeout=150000)
                await capture("approve")
                assert not (work / "result.txt").exists()
                await click("仅允许这一次")
                await page.locator(".answer").wait_for(timeout=150000)
                assert (work / "result.txt").read_text(encoding="utf-8") == "测试内容"
                await click("执行记录")
                await capture("task")
                await click("撤销")
                await click("撤销更改")
                await page.get_by_text("已撤销", exact=True).first.wait_for()
                assert not (work / "result.txt").exists()
                await page.locator(".new").click()
                await page.locator(".session-main").first.click()
                await page.locator(".answer").wait_for()
                assert not errors, errors
                if not real:
                    await page.locator(".new").click()
                    await area.fill("再创建一个 result.txt")
                    await click("发送任务")
                    await page.locator(".approval").wait_for()
                    await click("拒绝并停止")
                    await page.locator(".line-note.stop").wait_for()
                    assert not (work / "result.txt").exists()
                    await page.locator(".new").click()
                    await area.fill("新建 hello.txt")
                    await click("发送任务")
                    await click("停止任务")
                    await page.locator(".line-note.stop").wait_for()
                    assert not (work / "result.txt").exists()
                    await check_history(svc, page, work)
                    assert not errors, errors
                await browser.close()
                print("UI PASS", "model" if real else "scripted")
        finally:
            await svc.close()


if __name__ == "__main__":
    asyncio.run(run("--real" in sys.argv))
