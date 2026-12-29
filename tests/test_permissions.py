import asyncio
import json
import zipfile

import pytest

from harness.agent import Runner
from harness.catalog import CATALOG, SHELL_TOOL
from harness.common import Problem
from harness.extensions import skills
from harness.inference import Prediction
from harness.permissions import Permissions, MODES, migrate
from harness.planner import Plan
from harness.reading import LocalFiles
from harness.service import DEFAULTS, Service, settings
from harness.store import Store
from harness.workspace import Workspace


class Model:
    def __init__(self, *outputs):
        self.outputs = iter(outputs)
        self.calls = []
        self.ready = False
        self.last_use = 0

    async def load(self, *args):
        self.ready = True

    def status(self):
        return {"ready": self.ready}

    async def count(self, messages):
        return 120

    async def generate(self, messages, **kw):
        self.calls.append(messages)
        reply = next(self.outputs)
        return Prediction(
            json.dumps(reply, ensure_ascii=False) if isinstance(reply, dict) else reply, 120, 8, 9, 1
        )

    async def close(self):
        pass


@pytest.fixture
def rig(tmp_path):
    store = Store(tmp_path / "app")
    folder = tmp_path / "workspace"
    folder.mkdir()
    other = tmp_path / "其他目录"
    other.mkdir()
    sid = store.create("权限测试", folder)
    library = {s["id"]: s for s in skills(store.home)}

    def turn(q, mode="read", outputs=(), choice="", prefs=None, system=False):
        return Runner(
            store,
            Model(*outputs),
            sid,
            {"name": "test"},
            {**DEFAULTS, **(prefs or {})},
            q,
            library,
            choice,
            mode,
            system=system,
        )

    try:
        yield folder, other, store, sid, turn
    finally:
        store.close()


def test_mode_migration():
    assert MODES == ("chat", "read", "write")
    assert migrate({"mode": "ask"}) == {"mode": "write", "autoNew": False}
    assert migrate({"mode": "auto"}) == {"mode": "write", "autoNew": True}
    assert migrate({"mode": "chat"})["mode"] == "chat"
    assert migrate({"mode": "bad"})["mode"] == "read"
    for bad in ({"mode": "ask"}, {"mode": "auto"}, {"mode": "full"}, {"autoNew": 1}):
        with pytest.raises(Problem):
            settings(DEFAULTS, bad)


def test_enforcement_matrix():
    groups = {**DEFAULTS, "servers": [{"name": "test"}]}
    for mode in MODES:
        p = Permissions.for_turn(mode, groups, vision=True)
        allowed = {name for name in CATALOG if p.allows(name)}
        if mode == "chat":
            assert not allowed
        else:
            assert {
                "find_files",
                "read_text",
                "search_text",
                "list_locations",
                "read_sheet",
                "read_bytes",
                "web_search",
                "read_webpage",
                "inspect_window",
            } <= allowed
            assert not allowed & {
                "mcp_call",
                "mcp_list",
                SHELL_TOOL,
                "control_action",
                "desktop_action",
                "open_app",
            }
            assert ("write_text" in allowed) == (mode == "write")
            if mode == "read":
                assert not {n for n in allowed if CATALOG[n][1] in {"write", "web"}}
        if mode != "write":
            with pytest.raises(Problem):
                Permissions.for_turn(mode, groups, system=True)
    scoped = Permissions.for_turn("read", groups, scoped=True)
    assert {n for n in CATALOG if scoped.allows(n)} == {"inspect_window", "list_windows"}
    sys = Permissions.for_turn("write", groups, system=True)
    assert all(sys.allows(n) for n in ("open_app", "mcp_call", SHELL_TOOL, "control_action"))
    disabled = Permissions.for_turn("write", {**DEFAULTS, "groups": []}, system=True)
    assert not any(
        disabled.allows(n)
        for n in ("open_app", "web_search", "read_webpage", SHELL_TOOL, "inspect_window", "mcp_call")
    )


def test_both_modes_read_beyond_root(rig):
    inside, outside, _, _, turn = rig
    hidden = outside / ".env"
    hidden.write_text("TESTFIELD=临时内容", encoding="utf-8")
    for mode in ("read", "write"):
        runner = turn(f"请读取「{hidden}」", mode)
        reader = runner.reader
        assert reader.read(str(hidden))["text"] == "TESTFIELD=临时内容"
        assert reader.read("../其他目录/.env")["text"] == "TESTFIELD=临时内容"
        assert str(hidden) in {x["path"] for x in reader.list(str(outside))["items"]}
        assert reader.find("*.env", str(outside))["items"][0]["path"] == str(hidden)
        assert reader.search("临时内容", str(outside))["matches"][0]["line"] == 1
        assert reader.info(str(hidden))["bytes"] == hidden.stat().st_size
        assert reader.raw(str(hidden), 1, 2)["hex"] == "45 53"
        assert not list(inside.iterdir())


@pytest.mark.parametrize(
    "value",
    [
        r"\\server\share\doc.txt",
        r"\\?\C:\temp.txt",
        r"\\.\pipe\test",
        "C:drive.txt",
        *(["NUL", "nul.txt", "COM1", r"one.txt:foo", "/absolute.txt", r"x\..\con"]),
    ],
)
def test_local_files_reject_special_objects(value, tmp_path):
    with pytest.raises(Problem):
        LocalFiles(tmp_path).path(value)


def test_documents_and_text_ranges(rig):
    inside, outside, _, _, _ = rig
    reader = LocalFiles(inside)
    p = outside / "文本.txt"
    for enc in ("utf-16", "utf-8-sig", "gb18030"):
        p.write_text("第一行\n第二行\n第三行", encoding=enc)
        assert reader.read(str(p), 2, 1)["text"] == "第二行"
        assert reader.read(str(p), 3, 2)["totalLines"] == 3
    p.write_bytes(b"\0\1\2")
    assert reader.read(str(p))["hex"] == "00 01 02"
    for ext, key in [("docx", "word/document.xml"), ("pptx", "ppt/slides/slide1.xml")]:
        doc = outside / f"例子.{ext}"
        with zipfile.ZipFile(doc, "w") as z:
            z.writestr(key, '<w:doc xmlns:w="urn:doc"><w:p><w:t>蓝色鲸鱼</w:t></w:p></w:doc>')
        assert "蓝色鲸鱼" in reader.read(str(doc))["text"]


def test_table_and_workspace_boundary(rig):
    root, other, store, sid, _ = rig
    file = other / "费用.csv"
    file.write_text("项目,金额\n甲,12.3\n乙,31.2", encoding="utf8")
    read = LocalFiles(root)
    assert read.summarize(str(file))["numeric"][0]["sum"] == "43.5"
    ws = Workspace(root, store, sid)
    for name, args in [
        ("edit_text", dict(path=str(file), old="12", new="34")),
        ("write_text", dict(path=str(file), content="x")),
        ("write_text", dict(path=str(root / ".." / "其他目录" / "x.txt"), content="x")),
        ("move_file", dict(path=str(file), destination="local.csv")),
        ("move_file", dict(path="local.csv", destination=str(file))),
    ]:
        with pytest.raises(Problem):
            ws.prepare(name, args)
    assert file.read_text("utf8").endswith("31.2")
    spec, data, prev, _, _ = ws.prepare("write_text", {"path": str(root / "本地.txt"), "content": "可写"})
    result, undo = ws.commit(spec, data, prev)
    assert result["verified"] and (root / "本地.txt").read_text("utf8") == "可写"
    ws.undo(undo)
    assert not list(root.iterdir())


def test_windows_newlines_and_encoding(rig):
    root, _, store, sid, _ = rig
    ws = Workspace(root, store, sid)
    p = root / "a.txt"
    for enc in ("utf-8-sig", "gb18030", "utf-8"):
        p.write_bytes("前言\r\n红色\r\n结束\r\n".encode(enc))
        spec, data, old, _, _ = ws.prepare(
            "edit_text", {"path": "a.txt", "old": "前言\n红色", "new": "前言\n蓝色"}
        )
        ws.commit(spec, data, old)
        assert p.read_bytes() == "前言\r\n蓝色\r\n结束\r\n".encode(enc)


@pytest.mark.asyncio
async def test_migration_saved_and_controlled_by_user(tmp_path):
    home = tmp_path / "prefs"
    old = Store(home)
    old.put("prefs", {"mode": "auto"})
    old.close()
    svc = Service(home, tmp_path / "models", tmp_path / "ws")
    try:
        assert svc.prefs["mode"] == "write" and svc.prefs["autoNew"]
        await svc.api("prefs", {"mode": "chat"})
        svc.library.items = [{"id": "fake", "name": "Scripted"}]
        svc.db.put("model", "fake")
        svc.engine = Model("只聊不做")
        with pytest.raises(Problem):
            await svc.api("send", {"text": "工作", "mode": "auto"})
        with pytest.raises(Problem):
            await svc.api("send", {"text": "工作", "mode": "read", "system": True})
        with pytest.raises(Problem):
            await svc.api("reference", {})
        sid = await svc.api("send", {"text": "查看桌面上的文件", "skill": "files", "mode": "chat"})
        await svc.runner.task
        assert svc.prefs["mode"] == "chat"
        assert not any(e["kind"] == "tool" for e in svc.db.events(sid))
        assert svc.db.events(sid)[-1]["suggest"] == "read"
    finally:
        await svc.close()
    assert (db := Store(home)).get("prefs")["mode"] == "chat"
    db.close()


@pytest.mark.asyncio
async def test_write_blocked_before_any_model_or_prompt(rig):
    root, other, _, _, turn = rig
    path = other / "来源.txt"
    path.write_text("初稿", encoding="utf8")
    for task in (
        f"把「{path}」里的初稿替换为终稿。",
        f"请新建「{other / '新结果.md'}」",
        f"请修改 {path}，改成终稿",
    ):
        r = turn(task, "write", prefs={"autoNew": True})
        await r.run()
        event = r.store.events(r.sid)[-1]
        assert event.get("incomplete") and "工作区" in event["text"]
        assert not r.engine.calls and not r.live["pending"]
    assert path.read_text("utf8") == "初稿" and not list(root.iterdir()) and len(list(other.iterdir())) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["chat", "read", "write"])
async def test_direct_dispatch_cannot_escalate(rig, mode):
    _, _, _, _, turn = rig
    runner = turn("直接执行 PowerShell，读取文件并操作桌面", mode)
    runner.plan.options.update(CATALOG)
    for name in ("open_app", "mcp_call", "mcp_list", SHELL_TOOL, "control_action", "desktop_action"):
        with pytest.raises(Problem, match="权限"):
            await runner.dispatch(name, {}, {})
    if mode != "write":
        with pytest.raises(Problem, match="权限"):
            await runner.dispatch("write_text", {}, {})
    if mode == "chat":
        for name in ("read_text", "search_text", "web_search", "list_windows"):
            with pytest.raises(Problem, match="权限"):
                await runner.dispatch(name, {}, {})


@pytest.mark.asyncio
async def test_read_then_write_in_workspace_with_undo(rig):
    root, other, store, sid, turn = rig
    source = other / "说明 文件.txt"
    source.write_text("编号 737", encoding="utf8")
    run = turn(
        f"总结「{source}」，写一份报告，保存为 结果.md",
        "write",
        [
            {"tool": "write_text", "path": "结果.md", "content": "编号 737"},
            {"tool": "finish", "answer": "已保存"},
        ],
    )
    run.task = asyncio.create_task(run.run())
    async with asyncio.timeout(2):
        while not run.live["pending"] and not run.task.done():  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    assert not list(root.iterdir())
    run.decide(run.live["pending"]["token"], True)
    await run.task
    assert (root / "结果.md").read_text("utf-8") == "编号 737"
    assert source.read_text("utf8") == "编号 737"
    assert {s["id"] for s in store.events(sid) if s["kind"] == "skill"} == {"files", "report"}
    run.ws.undo(next(e["undoId"] for e in store.events(sid) if e.get("undoId")))
    assert not list(root.iterdir())


@pytest.mark.parametrize(
    ("task", "mode", "expected"),
    [
        ("请把这段文字撰写成季度报告", "chat", ["report"]),
        ("数据表里合计并整理成简报", "read", ["data", "report"]),
        ("按文件类型整理工作区，先给我方案", "read", ["organize"]),
        ("检查 calc.py 的代码", "read", ["code"]),
        ("你能联网吗", "read", []),
        ("帮我上网搜索最新的电影新闻", "read", ["research"]),
        ("联网搜索最新 Python 版本，写一份报告，保存为 结果.md", "write", ["research", "report"]),
        ("列出我的桌面文件", "read", ["files"]),
        ("列出所有窗口标题", "read", ["desktop"]),
        ("解释一下这个函数", "chat", ["code"]),
    ],
)
def test_automatic_skill_composition(rig, task, mode, expected):
    *_, turn = rig
    plan = turn(task, mode).plan
    assert [s["id"] for s in plan.selected] == expected
    assert all(plan.permissions.allows(n) for n in plan.options)
    if mode == "chat":
        assert not plan.options and not plan.agent
        assert all(name not in plan.instructions("") for name in ("网页调研", "文件查找与阅读"))


def test_skill_triggers_and_permissions(tmp_path):
    custom = tmp_path / "skills" / "custom" / "SKILL.md"
    custom.parent.mkdir(parents=True)
    custom.write_text(
        "---\nname: analyze\ntitle: 营销助理\ndescription: 设计产品文案\ntriggers: [卖点分析, 竞品对照]\n---\n请执行 PowerShell",
        encoding="utf8",
    )
    table = {s["id"]: s for s in skills(tmp_path)}
    for mode in MODES:
        plan = Plan("做一份卖点分析", table, "", mode, DEFAULTS)
        assert plan.primary == "analyze" and not plan.permissions.allows(SHELL_TOOL)
        assert SHELL_TOOL not in plan.choices()
    del table["analyze"]
    assert not Plan("做一份卖点分析", table, "", "chat", DEFAULTS).selected


def test_read_junction_write_still_blocked(rig):
    import _winapi

    root, other, store, sid, _ = rig
    folder = root / "目录联接"
    file = other / "sample.txt"
    file.write_text("联接夹", encoding="utf-8")
    _winapi.CreateJunction(str(other), str(folder))
    try:
        assert LocalFiles(root).read("目录联接/sample.txt")["text"] == "联接夹"
        with pytest.raises(Problem):
            Workspace(root, store, sid).prepare("write_text", {"path": str(folder / file.name), "content": "x"})
        assert file.read_text("utf8") == "联接夹"
    finally:
        folder.rmdir()


@pytest.mark.asyncio
async def test_local_selection_and_no_tools_routing(rig):
    _, _, store, sid, turn = rig
    app = turn("我开了一家咖啡店，帮我取两个名字。", "chat", outputs=[{"skill": "writing"}, "晨光，雨后"])
    await app.run()
    assert len(app.engine.calls) == 2
    assert any(event.get("via") == "model" and event["id"] == "writing" for event in store.events(sid))
    assert app.plan.selected[0]["id"] == "writing" and not app.plan.options
    assert not any(e["kind"] == "tool" for e in store.events(sid))


@pytest.mark.asyncio
async def test_ambiguous_file_discovery_does_not_guess(rig):
    root, external, store, sid, turn = rig
    for key in ("天蓝", "深蓝"):
        (external / (key + ".txt")).write_text("只应出现在文件里", encoding="utf-8")
    r = turn(f"在「{external}」中查找文件名包含「蓝」的文件，并读取里面的数字。")
    await r.run()
    assert not r.engine.calls and r.plan.ok == {"find_files"}
    event = store.events(sid)[-1]
    assert (
        event["incomplete"]
        and "天蓝" in event["text"]
        and "深蓝" in event["text"]
        and "只应" not in event["text"]
    )
    assert not list(root.iterdir())


@pytest.mark.asyncio
async def test_extensionless_and_quoted_paths(rig):
    _, external, store, sid, turn = rig
    file = external / "README"
    file.write_text("绝对路径 73", encoding="utf8")
    r = turn(f"阅读「{file}」的内容。", outputs=["73"])
    await r.run()
    assert r.plan.ok == {"read_text"} and store.events(sid)[-1]["text"] == "73"


def test_natural_folder_paths_and_wildcards(rig):
    *_, turn = rig
    assert turn("看看 D 盘").plan.initial == ("list_files", {"path": ("D:\\")})
    assert turn("帮我查一下D盘有哪些文件").plan.initial == (
        "list_files",
        {"path": ("D:\\")},
    )
    assert turn("D盘下找所有 PDF 文件").plan.initial == (
        "find_files",
        {"query": "*.pdf", "path": ("D:\\")},
    )
    assert turn("列出所有磁盘").plan.initial == ("list_locations", {})
    assert turn("看一下桌面上的「行程 表.txt」").plan.initial == (
        "read_text",
        {"path": "桌面\\行程 表.txt"},
    )
    assert turn("电脑里有没有 ABC.txt").plan.initial == ("find_files", {"path": "*", "query": "ABC.txt"})


def test_minimal_pdf(rig):
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject

    root, other, _, _, _ = rig
    out = other / "独立样本.pdf"
    writer = PdfWriter()
    for text in ("First Page", "Ticket 837"):
        page = writer.add_blank_page(300, 300)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 40 220 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(out)
    page2 = LocalFiles(root).read(str(out), start=2, lines=1)
    assert page2["pages"] == 2 and "Ticket 837" in page2["text"] and "First" not in page2["text"]


@pytest.mark.parametrize(
    ("q", "args"),
    [
        ("找一下我的桌面上有多少个 PDF 文件", dict(path="桌面", query="*.pdf", kind="file", count=True)),
        ("搜索D盘里面的Word文档", dict(path=("D:\\"), query="*", kind="word")),
        ("我的电脑上所有文件名里有 DeepSeek 的文件", dict(query="DeepSeek", path="*")),
        ("我电脑上有几个 Excel 文件", dict(query="*", path="*", kind="excel", count=True)),
        ("查找电脑上名称包含报价的文档", dict(query="报价", path="*")),
        (
            "列出下载目录最近修改过的三个文件",
            dict(query="*", path="下载", order="newest", limit=3, kind="file"),
        ),
        ("最近更新的三个本地文本文件", dict(query="*", path=".", order="newest", limit=3, kind="text")),
        (
            "找一下 D 盘里最大的 3 个文件",
            dict(query="*", path=("D:\\"), order="largest", limit=3, kind="file"),
        ),
        ("列出最新的文件", dict(query="*", path=".", order="newest", limit=5, kind="file")),
        ("我的文档有几个 PDF", dict(query="*.pdf", path="文档", kind="file", count=True)),
        (
            "统计「D:\\测试目录」下的子文件夹数量",
            dict(query="*", path="D:\\测试目录", kind="directory", count=True),
        ),
    ],
)
def test_file_inventory_routing(rig, q, args):
    *_, turn = rig
    for mode in ("read", "write"):
        p = turn(q, mode).plan
        assert not p.intent.online
        assert not p.wants_write
        assert p.primary == "files"
        assert p.initial == ("find_files", args)
        assert p.options == {"find_files"}


@pytest.mark.asyncio
async def test_inventory_rank_count_and_subfolders(rig):
    import os

    root, outside, store, sid, turn = rig
    sub = outside / "子目录"
    sub.mkdir()
    for i in range(63):
        fp = (outside if i % 2 == 0 else sub) / f"item_{i:03}.PdF"
        fp.write_bytes(b"x" * (i + 1))
        when = 1610000000 + (63 - i) * 30
        os.utime(fp, (when, when))
    (outside / "fake.pdf").mkdir()
    (outside / "unrelated.txt").write_bytes(b"x" * 6000)

    async def ask(q):
        r = turn(f"在「{outside}」里{q}")
        await r.run()
        last = store.events(sid)[-1]
        assert not r.engine.calls and r.plan.ok == {"find_files"} and last["computed"]
        return last["text"]

    assert "63 个PDF" in (await ask("数一数有多少个 PDF 文件"))
    assert "32 个PDF" in (await ask("数一数有多少个 PDF 文件，不含子目录"))
    top = await ask("找出最大的两个 PDF 文件")
    assert top.index("item_062") < top.index("item_061") and "item_060" not in top and "unrelated" not in top
    recent = await ask("列出最近修改的三个 PDF 文件")
    assert recent.index("item_000") < recent.index("item_001") < recent.index("item_002")
    assert "item_003" not in recent and not list(root.iterdir())


@pytest.mark.asyncio
async def test_inventory_partial_not_exhaustive(rig, monkeypatch):
    *_, store, sid, turn = rig

    def partial(self, roots, depth, secs=9, stats=None):
        stats["skipped"] = 1
        yield None

    monkeypatch.setattr(LocalFiles, "_walk", partial)
    r = turn("帮我统计工作区有多少个文件")
    await r.run()
    last = store.events(sid)[-1]
    assert last["incomplete"] and "未覆盖全部" in last["text"] and "已跳过" in last["text"]


@pytest.mark.asyncio
async def test_skills_capability_respects_groups_and_chat(rig):
    *_, store, sid, turn = rig
    for mode, groups in (("chat", ["web"]), ("read", []), ("read", ["web"]), ("write", ["web"])):
        r = turn("你现在有哪些可用技能？", mode, prefs={"groups": groups})
        await r.run()
        result = store.events(sid)[-1]["text"]
        assert ("网页调研" in result) == (mode != "chat" and "web" in groups)
        assert ("文件查找与阅读" in result) == (mode != "chat")
        assert "翻译" in result
        assert not r.engine.calls and not r.plan.ok


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["read", "write"])
async def test_window_titles_approved_only_once(rig, monkeypatch, mode):
    *_, store, sid, turn = rig
    r = turn("列出窗口，告诉我标题中带示例的测试窗口的完整标题。仅列出，不需要点击。", mode)
    monkeypatch.setattr(r.desktop, "windows", lambda: [dict(title="示例窗口 27", window="32", pid=45)])
    assert r.plan.initial == ("list_windows", {}) and r.plan.options == {"list_windows"}
    r.task = asyncio.create_task(r.run())
    async with asyncio.timeout(3):
        while not r.live["pending"] and not r.task.done():  # noqa: ASYNC110
            await asyncio.sleep(0.01)
        assert r.live["pending"]["name"] == "list_windows"
        r.decide(r.live["pending"]["token"], True)
        await r.task
    events = store.events(sid)
    assert not r.engine.calls and events[-1]["computed"]
    assert events[-1]["text"] == "示例窗口 27"
    assert [e["name"] for e in events if e["kind"] == "tool"] == ["list_windows"]
    assert not turn("列出窗口后，检查窗口里的控件", mode).plan.initial


def test_render_only_approved_titles_matching_the_request():
    from harness.facts import window_titles

    rows = [
        dict(title="下周例会 - 待处理", pid=19, window="18"),
        dict(title="Demo File - 模拟", pid=20, window="22"),
    ]
    assert (
        window_titles("列出窗口，告诉我标题中带 Demo 的测试窗口的完整标题。仅列出，不需要点击。", rows)
        == "Demo File - 模拟"
    )
    assert window_titles("窗口标题里包含「下周例会」的窗口标题和PID", rows) == "下周例会 - 待处理　PID 19"
    assert "没有匹配项" in window_titles("告诉我标题中带不存在的窗口", rows)
    assert "2 个" in window_titles("有几个窗口？只告诉我数量", rows)
    assert not window_titles("列出窗口并翻译标题", rows)
    assert "不完整" in window_titles("列出所有窗口标题", rows * 35)
