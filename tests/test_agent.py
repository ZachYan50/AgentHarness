import asyncio
import json

import pytest
from harness.agent import Runner
from harness.catalog import CATALOG, SHELL_TOOL
from harness.common import Problem
from harness.platform_desktop import launch_target
from harness.extensions import skills
from harness.inference import Prediction
from harness.planner import Plan, partial_answer, decode_action, response_schema
from harness.service import DEFAULTS, Service
from harness.store import Store


def make_plan(q, **extra):
    return Plan(
        q,
        extra.get("skills", {}),
        "",
        extra.get("mode", "write"),
        extra.get("prefs", DEFAULTS),
        system=extra.get("system", False),
    )


@pytest.mark.parametrize("mode", ["chat", "read"])
def test_restricted(mode):
    p = make_plan("打开记事本、启动命令再访问 https://example.com 并创建文件", mode=mode)
    assert all(CATALOG[x][1] in ("read", "lookup") for x in p.options)
    assert not p.options if mode == "chat" else not p.permissions.writable


def test_routing_and_progress(tmp_path):
    items = {x["id"]: x for x in skills(tmp_path)}
    p = make_plan("把 1.txt 移动到 归档/文档.txt，不要改动其他文件", skills=items)
    assert p.primary == "organize" and "finish" not in p.choices()
    p.record("list_files", {}, True, "ok")
    assert "move_file" in p.choices()
    p.record("move_file", {}, True, "ok")
    assert "finish" in p.choices() and "move_file" not in p.choices()
    p = make_plan("修改 a.py 并替换内容，不运行命令")
    assert SHELL_TOOL not in p.options
    p = make_plan("在终端执行命令 Write-Output 4", system=True)
    assert p.pending() == [[SHELL_TOOL]]
    p = make_plan("请列出当前目录，不要创建文件")
    assert not set(p.choices()) & {"write_text", "move_file", "edit_text"}
    p = make_plan("新建报告 report.md")
    assert "edit_text" not in p.options
    p = make_plan("打开计算器", system=True)
    assert p.choices() == ["open_app", "ask_user"]
    with pytest.raises(Problem):
        launch_target("unknown", [])
    p = make_plan("打开计算器", prefs={**DEFAULTS, "groups": []})
    assert "open_app" not in p.options


def test_json_and_grammar():
    assert partial_answer('{"tool":"finish","answer":"第一行\\n第二') == "第一行\n第二"
    assert partial_answer('{"tool":"write_text","content":"hello"}') == ""
    assert decode_action('{"tool":"finish","answer":"hello"}', ["finish"])[1]["answer"] == "hello"
    with pytest.raises(ValueError):
        decode_action('{"tool":"powershell"}', ["finish"])
    grammar = response_schema(["write_text"])
    assert grammar["required"] == ["tool", "path", "content"] and grammar["additionalProperties"] is False


class Scripted:
    def __init__(self, *responses):
        self.answers = iter(responses)
        self.last_use = 0
        self.ready = False
        self.loaded = None

    async def load(self, *a):
        pass

    async def count(self, messages):
        return 90

    async def generate(self, messages, **kwargs):
        response = next(self.answers)
        return Prediction(json.dumps(response), 90, 12, 10, 1.2)

    async def close(self):
        pass

    def status(self):
        return dict(ready=False, loading=False, available=True)


@pytest.fixture
def app(tmp_path):
    s = Store(tmp_path / "data")
    w = tmp_path / "work"
    w.mkdir()
    sid = s.create("sample", w)

    def setup(*replies, q="创建 hello.txt", mode="write", auto=False):
        r = Runner(
            s, Scripted(*replies), sid, dict(name="test"), {**DEFAULTS, "autoNew": auto}, q, {}, "", mode
        )
        r.task = asyncio.create_task(r.run())
        return r

    try:
        yield setup, s, sid, w
    finally:
        s.close()


CREATE = dict(tool="write_text", path="hello.txt", content="hi")
FINAL = dict(tool="finish", answer="ok")


async def wait_for_approval(r):
    async with asyncio.timeout(4):
        while r.live["pending"] is None:  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    return r.live["pending"]["token"]


@pytest.mark.asyncio
async def test_ask_and_refusal(app):
    setup, s, sid, w = app
    r = setup(CREATE, FINAL)
    token = await wait_for_approval(r)
    assert not (w / "hello.txt").exists()
    with pytest.raises(Problem):
        r.decide("stale token", True)
    r.decide(token, False)
    await r.task
    assert not (w / "hello.txt").exists()
    assert s.events(sid)[-1]["kind"] == "stop"


@pytest.mark.asyncio
async def test_approval_and_undo(app):
    setup, s, sid, w = app
    r = setup(CREATE, FINAL)
    token = await wait_for_approval(r)
    r.decide(token, True)
    await r.task
    assert (w / "hello.txt").read_text() == "hi"
    action = next(x for x in s.events(sid) if x["kind"] == "tool")
    assert action["approved"] and action["ok"]
    r.ws.undo(action["undoId"])
    assert not (w / "hello.txt").exists()


@pytest.mark.asyncio
async def test_stop(app):
    setup, s, sid, w = app
    r = setup(CREATE, FINAL)
    await wait_for_approval(r)
    r.cancel()
    await r.task
    assert not (w / "hello.txt").exists()
    assert s.events(sid)[-1]["kind"] == "stop"


@pytest.mark.asyncio
async def test_auto_never_overwrites(app):
    setup, s, sid, w = app
    (w / "hello.txt").write_text("important")
    r = setup(CREATE, FINAL, auto=True)
    r.decide(await wait_for_approval(r), False)
    await r.task
    assert (w / "hello.txt").read_text() == "important"


@pytest.mark.asyncio
async def test_auto_unsafe_extension(app):
    setup, s, sid, w = app
    r = setup({**CREATE, "path": "program.cmd"}, auto=True)
    r.decide(await wait_for_approval(r), False)
    await r.task
    assert not (w / "program.cmd").exists()


@pytest.mark.asyncio
async def test_missing_evidence(app):
    setup, s, sid, w = app
    r = setup(FINAL, FINAL, auto=True)
    await r.task
    assert s.events(sid)[-1]["kind"] == "error"
    assert not (w / "hello.txt").exists()


@pytest.mark.asyncio
async def test_unavailable_file_stops_repeating(app):
    setup, s, sid, w = app
    attempt = dict(tool="read_text", path="../private")
    r = setup(attempt, attempt, attempt, q="查看文件里的内容", mode="read")
    await r.task
    assert s.events(sid)[-1]["kind"] == "error"
    actions = [e for e in s.events(sid) if e["kind"] == "tool"]
    assert len(actions) == 3 and not any(e["ok"] for e in actions)


@pytest.mark.asyncio
async def test_invalid_portable_import(tmp_path):
    service = Service(tmp_path / "state", tmp_path / "models", tmp_path / "workspace")
    try:
        assert not (await service.api("state", {}))["models"]
        with pytest.raises(Problem):
            await service.api("send", {"text": "hi"})
        with pytest.raises(Problem):
            await service.api("prefs", {"ctx": 999999999})
        with pytest.raises(Problem):
            await service.api("unknown", {})
        await service.api("prefs", {"theme": "dark", "threads": 1})
        assert service.prefs["theme"] == "dark"
    finally:
        await service.close()


def test_action_contracts(tmp_path):
    from harness.planner import output_name

    assert output_name("读取 a.csv，另存为 归档/结果.xlsx") == "归档/结果.xlsx"
    assert output_name("创建 名单.md，记录明细") == "名单.md"
    for verb in ("另存到", "保存到", "写入到", "导出到", "导出至", "导出为", "export to"):
        assert output_name(f"读取 a.csv，{verb} 归档/日汇总.xlsx") == "归档/日汇总.xlsx"
    assert "finish" not in make_plan("新建 结果.md").choices()
    assert response_schema(["write_sheet"], "统计.xlsx")["properties"]["path"] == {"const": "统计.xlsx"}
    assert response_schema(["inspect_window"], windows={"423": {}})["properties"]["window"]["enum"] == ["423"]
    p = make_plan("如何打开 PowerShell 运行一条命令？")
    assert not p.agent
    p = make_plan("打开记事本，用控件填写输入框，禁止用鼠标", system=True)
    assert "open_app" in p.choices() and "desktop_action" not in p.options


def test_summary_normalization_and_guard():
    runner = object.__new__(Runner)
    runner.plan = make_plan("把 sales.csv 的金额合计另存为 总计.xlsx，第一行表头，第二行是总计。")
    runner.plan.record("summarize_sheet", {}, True, '{"numeric":[{"column":"金额","sum":"35.10"}]}')
    args = {"path": "总计.xlsx", "rows": [["金额合计", "35.10"]]}
    runner.verify_summary(args)
    assert args["rows"] == [["金额合计"], [35.1]]
    with pytest.raises(Problem):
        runner.verify_summary({"rows": [["金额"], [351]]})


@pytest.mark.asyncio
async def test_workspace_sample_and_restore(tmp_path):
    work = tmp_path / "work"
    svc = Service(tmp_path / "state", tmp_path / "models", work)
    try:
        original = svc.workspace
        await svc.api("sample", {})
        assert svc.workspace != original and (svc.workspace / "销售记录.csv").is_file()
        assert not list(work.iterdir())
        await svc.api("defaultWorkspace", {})
        assert svc.workspace == original
    finally:
        await svc.close()


def test_multiple_named_files_never_finish_early():
    p = make_plan("将 梅.txt 和 兰.txt 都移动到 图鉴 文件夹，保留 旧.txt 在原处。")
    assert "move_file" not in p.choices()
    p.record("list_files", {}, True, "{}")
    assert p.choices() == ["move_file"]
    assert p.bindings()["move_file"] == {"path": "梅.txt", "destination": "图鉴/梅.txt"}
    p.record("move_file", p.bindings()["move_file"], True, "{}")
    assert p.choices() == ["move_file"]
    p.record("move_file", p.bindings()["move_file"], False, "失败")
    assert "finish" not in p.choices() and p.bindings()["move_file"]["path"] == "兰.txt"
    p.record("move_file", p.bindings()["move_file"], True, "{}")
    assert p.choices() == ["finish"]


def test_report_must_read_both_sources():
    q = "读取 A.txt 和 B.txt，把事实写入 memo.md。"
    p = make_plan(q)
    for path in ("A.txt", "B.txt"):
        assert p.choices() == ["read_text"]
        assert p.bindings()["read_text"]["path"] == path
        p.record("read_text", {"path": path}, True, "{}")
    assert "write_text" in p.choices() and "finish" not in p.choices()


def test_group_read_only():
    p = make_plan("按城市分组计算 汇报.csv 的收入合计，保存为 报告.xlsx。", mode="read")
    assert not p.group_export
    p.record("read_sheet", {"path": "汇报.csv"}, True, '{"rows":[["城市","收入"]]}')
    p.record("group_sheet", {}, True, "{}")
    assert "finish" in p.choices() and not set(p.choices()) & {"write_text", "export_groups", "write_sheet"}


@pytest.mark.asyncio
async def test_group_export_bound_to_program_values(app):
    setup, s, sid, w = app
    (w / "sales.csv").write_text("城市,收入\n武汉,19.9\n武汉,-4.2\n上海,10\n", encoding="utf8")
    r = setup(
        dict(tool="read_sheet", path="sales.csv"),
        dict(tool="group_sheet", path="sales.csv", by="城市", value="收入", operation="sum"),
        dict(tool="export_groups", path="结果.xlsx"),
        FINAL,
        q="请把 sales.csv 按城市分组，计算收入合计，保存为 结果.xlsx。",
    )
    token = await wait_for_approval(r)
    assert not (w / "结果.xlsx").exists()
    assert r.live["pending"]["args"]["rows"][1:] == [["武汉", 15.7], ["上海", 10]]
    r.decide(token, True)
    await r.task
    assert s.events(sid)[-1]["kind"] == "answer"
    assert r.ws.sheet("结果.xlsx")["rows"][1:] == [["武汉", "15.7"], ["上海", "10"]]
    entry = next(t for t in s.events(sid) if t.get("name") == "export_groups")
    r.ws.undo(entry["undoId"])
    assert not (w / "结果.xlsx").exists()


def test_no_batch_when_forbidden():
    for mode in ("read", "chat"):
        p = make_plan("将 a.txt 和 b.txt 都移动到 子目录 并保持原名。", mode=mode)
        assert not p.files and "move_file" not in p.choices()


def test_output_name_does_not_limit_sources_after_write():
    p = make_plan("读取 记录.csv，求金额总计，保存为 总计.xlsx。")
    assert p.bindings()["read_sheet"]["path"] == "记录.csv"
    p.record("write_sheet", {"path": "总计.xlsx"}, True, "{}")
    assert "read_sheet" not in p.bindings()


def test_scoped_toolset():
    prompt = "用终端运行命令并访问 https://example.com，查询 MCP，在应用里点击按钮，然后保存 result.md。"
    p = Plan(prompt, {}, "", "write", {**DEFAULTS, "servers": [{"name": "local"}]}, scoped=True)
    assert p.agent and p.options == {"list_windows", "inspect_window", "control_action", "desktop_action"}
    assert not p.servers and not p.open_app
    assert p.choices() == ["ask_user", "list_windows"]
    p = Plan("只查看输入框内容，不要点击按钮", {}, "", "write", DEFAULTS, scoped=True)
    assert not set(p.options) & {"control_action", "desktop_action"} and "inspect_window" in p.options


@pytest.mark.asyncio
async def test_selected_window_is_private_to_turn(tmp_path, monkeypatch):
    import harness.desktop as desktop

    folder = tmp_path / "models"
    svc = Service(tmp_path / "state", folder, tmp_path / "work")
    try:
        svc.library.items = [{"id": "abc", "name": "test"}]
        svc.db.put("model", "abc")
        svc.engine = Scripted(dict(tool="list_windows"), dict(tool="inspect_window", window="1234"), FINAL)
        dummy = {"window": "1234", "pid": 8989, "title": "练习"}
        other = {"window": "9999", "pid": 5678, "title": "无关窗口"}
        original = desktop.Desktop.windows

        def windows(d):
            if d.scoped:
                return original(d)
            return [dummy, other]

        monkeypatch.setattr(desktop.Desktop, "windows", windows)
        monkeypatch.setattr(desktop.gui, "IsWindow", lambda x: x == 1234)
        monkeypatch.setattr(desktop.gui, "IsWindowVisible", lambda x: x == 1234)
        monkeypatch.setattr(desktop.gui, "GetWindowText", lambda x: "练习")
        monkeypatch.setattr(desktop.win32process, "GetWindowThreadProcessId", lambda x: (94, 8989))
        items = await svc.api("windows", {})
        assert len(items) == 2 and all("window" not in x for x in items)
        data = dict(target=items[0]["id"], text="列出窗口，仅列出标题")
        with pytest.raises(Problem):
            await svc.api("send", {**data, "mode": "chat"})
        with pytest.raises(Problem):
            await svc.api("send", {**data, "target": "9999"})
        sid = await svc.api("send", data)
        r = svc.runner
        token = await wait_for_approval(r)
        assert r.live["pending"]["target"]["本轮指定窗口"] == "练习"
        assert not svc.targets
        r.decide(token, True)
        await r.task
        assert "无关窗口" not in json.dumps(svc.db.events(sid), ensure_ascii=False)
        assert list(r.desktop.refs) == ["1234"]
        with pytest.raises(Problem):
            r.desktop.identify("9999")
        monkeypatch.setattr(desktop.gui, "GetWindowText", lambda x: "标题改变")
        with pytest.raises(Problem):
            r.desktop.windows()
        with pytest.raises(Problem):
            await svc.api("send", data)
    finally:
        await svc.close()


@pytest.mark.asyncio
async def test_direct_sum_uses_original_addends_only(app):
    setup, s, sid, w = app
    (w / "表单.csv").write_text("名称,费用\n甲,13.07\n乙,119.80\n丙,-6.10\n", encoding="utf8")
    r = setup(dict(tool="summarize_sheet", path="表单.csv"), q="求出 表单.csv 的费用合计，并列出依据。")
    await r.task
    answer = s.events(sid)[-1]
    assert answer["computed"]
    assert "13.07 + 119.80 + (-6.10) = 126.77" in answer["text"]
    assert "42.2567" not in answer["text"]


def test_no_simple_total_on_filter():
    from harness.facts import direct_total

    assert direct_total(make_plan("请统计 数据.csv 的金额合计，列出依据。"))
    for text in (
        "筛选 销售.csv 的记录，计算收入合计，只回答数字",
        "统计 数据.csv 的合计，列出依据并解释收入异常",
        "请统计 记录.csv 每项的合计，列出依据。",
    ):
        assert not direct_total(make_plan(text))


def test_category_in_total_request_cannot_be_certified_as_whole_column():
    from harness.facts import total_answer

    result = dict(
        source="销售.csv",
        columns=["名称", "金额"],
        numeric=[dict(column="金额", sum="42", empty=0, other=0, count=2)],
    )
    assert total_answer(make_plan("请统计 销售.csv 的金额合计，只回答数字。"), result) == "42"
    assert total_answer(make_plan("请统计 销售.csv 中蓝笔的金额合计，只回答数字。"), result) == ""


def test_discriminator_never_collides_with_argument_keys():
    for name, (_, _, spec) in CATALOG.items():
        assert "tool" not in spec["parameters"]["properties"], name
        schema = response_schema([name])
        assert len(schema["required"]) == len(set(schema["required"]))
        assert schema["properties"]["tool"] == {"const": name}


def test_extension_schema_is_bound_after_listing():
    from harness.pluginschema import arguments_schema

    p = make_plan(
        "使用MCP服务 example 调用 echo 工具",
        system=True,
        prefs={**DEFAULTS, "servers": [{"name": "example"}, {"name": "other"}]},
    )
    assert p.choices() == ["mcp_list"] and p.bindings()["mcp_list"]["server"] == ["example"]
    p.mcp["example"] = {
        "echo": arguments_schema(
            {
                "type": "object",
                "properties": {"msg": {"type": "string", "pattern": "[abc]"}},
                "required": ["msg"],
            }
        )
    }
    p.record("mcp_list", {"server": "example"}, True, "[]")
    assert "mcp_call" in p.choices() and "finish" not in p.choices()
    sc = response_schema(["mcp_call"], bindings=p.bindings(), method_schema=p.method_schema())
    assert sc["properties"]["tool"] == {"const": "mcp_call"}
    assert sc["properties"]["method"] == {"enum": ["echo"]}
    assert sc["properties"]["arguments"]["properties"]["msg"] == {"type": "string"}
    assert arguments_schema({"$ref": "https://example.org/"}) == {"type": "object"}


def test_group_discovery_reads_headers_instead_of_guessing_offsets():
    p = make_plan("把 销售记录.csv 按类别分组，统计金额合计，保存为 分类汇总.xlsx。")
    assert p.grouped and p.source_sheet == "销售记录.csv"
    first = response_schema(["read_sheet"], bindings=p.bindings(), header_only=True)
    assert first["properties"] == {"tool": {"const": "read_sheet"}, "path": {"const": "销售记录.csv"}}
    p.record("read_sheet", {"path": "销售记录.csv"}, True, '{"rows":[["类别","金额"]]}')
    aggregate = response_schema(["group_sheet"], bindings=p.bindings())
    assert "sheet" not in aggregate["properties"]
    assert aggregate["properties"]["value"] == {"const": "金额"}
    assert aggregate["properties"]["by"] == {"const": "类别"}
    plain = response_schema(["read_sheet"], bindings={"read_sheet": {"path": "其他.xlsx"}})
    assert {"sheet", "start", "rows"}.issubset(plain["properties"])


@pytest.mark.parametrize(
    "request_text,allow",
    [
        ("请把 sales.csv 按地区分组，计算金额合计。", True),
        ("请把 sales.csv 按地区分组，计算金额平均值。", True),
        ("把 sales.csv 中的蓝笔按地区分组，统计金额合计。", False),
        ("把 sales.csv 按地区分组，计算金额平均值和合计。", False),
        ("把 sales.csv 按地区分组，计算金额合计后按金额排名。", False),
        ("把 sales.csv 按地区分组，计算金额合计，只看华南。", False),
        ("把 sales.csv 按地区分组，计算金额合计，导出到 总计.xlsx。", True),
    ],
)
def test_direct_group_does_not_drop_filter_or_multi_metric(request_text, allow):
    plan = make_plan(request_text)
    plan.record("read_sheet", {"path": "sales.csv"}, True, '{"rows":[["商品","地区","金额"]]}')
    assert plan.grouped
    result = plan.resolved_table_step()
    assert bool(result) == allow
    if result:
        assert result[0] == "group_sheet"


def test_group_operation_ignores_metric_words_in_filenames():
    p = make_plan("把 最高金额.csv 按城市分组，计算收入合计，导出到 平均.xlsx。")
    assert p.group_op == "sum"
    assert p.target == "平均.xlsx"


def test_exact_file_routes_leave_conditions_to_planning():
    from harness.checklist import exact_move, FileChecklist

    assert exact_move("把 a.txt 移动到 归档/a.txt。", ["a.txt"], "归档/a.txt")
    assert not exact_move("把 a.txt 移动到 归档/a.txt，保留 a.txt 在原处。", ["a.txt"], "归档/a.txt")
    assert not exact_move("如果内容为空，把 a.txt 移动到 归档/a.txt。", ["a.txt"], "归档/a.txt")
    assert FileChecklist.build("把 a.txt 和 b.txt 都移动到 /tmp 目录。", "", ["move_file"], True, False) is None
    p = make_plan("读取 A.txt 和 B.txt，把事实写入 memo.md。")
    assert p.resolved_step() == ("read_text", {"path": "A.txt"})
    p = make_plan("读取 A.txt 和 B.txt 的第 5 行，把事实写入 memo.md。")
    assert not p.resolved_step()


@pytest.mark.asyncio
async def test_filter_cannot_be_dropped_from_approval_or_export(app):
    setup, s, sid, w = app
    (w / "sales.csv").write_text("城市,类别,收入\n武汉,A,19.9\n武汉,B,4.2\n上海,A,10\n", encoding="utf8")
    r = setup(q="请把 sales.csv 按城市分组，只统计类别=A 的收入合计，保存为 结果.xlsx。")
    token = await wait_for_approval(r)
    pending = r.live["pending"]
    assert pending["args"]["rows"][1:] == [["武汉", 19.9], ["上海", 10]]
    assert "类别=A" in pending["preview"]
    assert not (w / "结果.xlsx").exists()
    r.decide(token, True)
    await r.task
    assert r.ws.sheet("结果.xlsx")["rows"][1:] == [["武汉", "19.9"], ["上海", "10"]]
    assert "符合条件的有 2 行" in s.events(sid)[-1]["text"]
    assert not any(e["kind"] == "usage" for e in s.events(sid))


@pytest.mark.asyncio
async def test_filtered_numeric_total(app):
    setup, s, sid, w = app
    (w / "sales.csv").write_text("城市,收入\n武汉,19.9\n武汉,4.2\n上海,10\n", encoding="utf8")
    r = setup(q="请计算 sales.csv 中收入>=10 的收入合计，列出算式。", mode="read")
    await r.task
    last = s.events(sid)[-1]
    assert last.get("computed") and "19.9 + 10 = 29.9" in last["text"]
    assert "符合条件的有 2 行" in last["text"]
