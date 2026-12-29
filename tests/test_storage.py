from pathlib import Path
import struct
import pytest
from harness.common import Problem
from harness.hub import allowed_file, large_model, repository
from harness.models import inspect_model, MODEL_DIR, Library
from harness.store import Store
from harness.workspace import Workspace, check_root


@pytest.fixture
def ws(tmp_path):
    store = Store(tmp_path / "state")
    work = tmp_path / "files"
    work.mkdir()
    try:
        yield Workspace(work, store, store.create("Hello", work))
    finally:
        store.close()


def edit(work, tool="write_text", **args):
    spec, data, prev, auto, _ = work.prepare(tool, args)
    r, ident = work.commit(spec, data, prev)
    assert r["verified"] is True
    return ident, auto


@pytest.mark.parametrize(
    "name",
    [
        "../foo",
        "a/../../b",
        r"C:\Windows",
        r"\\server\dir\foo",
        ".env",
        ".env.local",
        ".ssh/config",
        "a:secret",
        "a/.git/config",
        *(["NUL.txt", "nul", "CON"]),
        "x. ",
        r"\\?\C:\Windows",
        "harness.db-shm",
    ],
)
def test_escape_and_private(ws, name):
    with pytest.raises(Problem):
        ws.path(name)


def test_forbid_root_and_data(ws):
    for p in (Path(ws.root.anchor), ws.store.home, ws.store.home.parent):
        with pytest.raises(Problem):
            check_root(p, ws.store.home)


def test_hard_link(ws):
    path = ws.root / "test"
    path.write_text("a")
    (ws.root / "other").hardlink_to(path)
    with pytest.raises(Problem):
        ws.read("other")


def test_junction(ws, tmp_path):
    import _winapi

    outside = tmp_path / "not-accessible"
    outside.mkdir()
    path = ws.root / "test-link"
    _winapi.CreateJunction(str(outside), str(path))
    try:
        with pytest.raises(Problem):
            ws.path("test-link/secret.txt")
    finally:
        path.rmdir()


def test_reversible_changes(ws):
    a, auto = edit(ws, path="data/文档.md", content="first")
    assert auto
    b, auto = edit(ws, "edit_text", path="data/文档.md", old="first", new="second")
    assert not auto
    c, auto = edit(ws, "move_file", path="data/文档.md", destination="archive/文本.md")
    assert not auto
    assert ws.read("archive/文本.md")["text"] == "second"
    assert ws.search("sec", "archive/文本.md")["matches"][0]["line"] == 1
    for ident in (c, b, a):
        ws.undo(ident)
    assert not (ws.root / "data/文档.md").exists()
    with pytest.raises(Problem):
        ws.undo(a)


def test_conflicts(ws):
    n, auto = edit(ws, path="tool.ps1", content="before")
    assert not auto
    spec, data, prev, *_ = ws.prepare("write_text", dict(path="tool.ps1", content="after"))
    path = ws.root / "tool.ps1"
    path.write_text("external")
    with pytest.raises(Problem):
        ws.commit(spec, data, prev)
    with pytest.raises(Problem):
        ws.undo(n)
    assert path.read_text() == "external"


def test_do_not_overwrite_move(ws):
    edit(ws, path="a.txt", content="a")
    edit(ws, path="b.txt", content="b")
    with pytest.raises(Problem):
        edit(ws, "move_file", path="a.txt", destination="b.txt")
    assert (ws.root / "b.txt").read_text() == "b"


def test_sheets(ws):
    edit(ws, "write_sheet", path="calc.xlsx", rows=[["ID", "金额"], ["A", 3.25], ["B", 1.73], ["=A1", None]])
    assert ws.sheet("calc.xlsx")["rows"][3][0] == "=A1"
    stat = ws.summarize("calc.xlsx")["numeric"][0]
    assert stat["sum"] == "4.98" and stat["count"] == 2 and stat["empty"] == 1
    edit(ws, path="a.csv", content="x,y\nalice,4\nbob,5\n")
    assert ws.summarize("a.csv")["numeric"][0]["sum"] == "9"


def test_multiturn_and_forget(ws):
    s, sid = ws.store, ws.sid
    s.log(sid, "user", text="hello")
    s.log(sid, "tool", artifact="x")
    s.log(sid, "answer", text="回复")
    s.log(sid, "user", text="unfinished")
    assert len(s.history(sid)) == 2 and "x" in s.history(sid)[-1]["content"]
    assert len(s.sessions("回复")) == 1
    edit(ws, path="x", content="X")
    s.delete(sid)
    assert not s.events(sid) and not list(s.db.execute("select * from undo"))
    assert (ws.root / "x").exists()


def test_models(tmp_path):
    path = tmp_path / "bad.gguf"
    for payload in (
        b"",
        b"NOTGGUF",
        b"GGUF" + struct.pack("<IQQ", 3, 400001, 2),
        b"GGUF" + struct.pack("<IQQQ", 3, 5, 1, 2**61),
    ):
        path.write_bytes(payload)
        with pytest.raises(Problem):
            inspect_model(path)
    with pytest.raises(Problem):
        inspect_model(tmp_path / "m.safetensors")
    if model := next(MODEL_DIR.glob("*.gguf"), None):
        item = inspect_model(model)
        assert item["params"] <= 4050000000 and item["quant"]
        store = Store(tmp_path / "db")
        lib = Library(store, tmp_path)
        try:
            assert not lib.items and lib.errors
            lib.add(str(model))
            assert lib.selected["id"] == item["id"]
            lib.remove(str(model))
            assert not lib.selected and model.exists()
        finally:
            store.close()


@pytest.mark.parametrize(
    "raw", ["http://example.org/me/model", "foo/../bar", "repo/evil?x", "example", "https://example.com/q/q"]
)
def test_invalid_repo(raw):
    with pytest.raises(Problem):
        repository(raw)


def test_download_guards():
    assert repository("https://huggingface.co/foo/bar/tree/main") == "foo/bar"
    assert not allowed_file("mmproj-model.gguf")
    assert not allowed_file("bad-00001-of-00004.gguf")
    assert not allowed_file("../file.gguf")
    assert large_model("Qwen3-8B-Instruct")
    assert not large_model("Qwen2.5-1.5B-Instruct")


@pytest.mark.parametrize(
    ("op", "values"),
    [("sum", [2.25, 4]), ("min", [-1, 4]), ("max", [3.25, 4]), ("mean", [1.125, 4]), ("count", [2, 1])],
)
def test_grouping_is_computed(ws, op, values):
    (ws.root / "sample.csv").write_text("部门,金额\n东,3.25\n西,4\n东,-1\n东,\n", encoding="utf-8")
    data = ws.grouped("sample.csv", "部门", "金额", op)
    assert data["skipped"] == 1 and data["groups"] == 2
    assert data["rows"][1:] == [["东", values[0]], ["西", values[1]]]
    edit(ws, "write_sheet", path="out.xlsx", rows=data["rows"])
    assert ws.sheet("out.xlsx")["rows"][1:] == [["东", str(values[0])], ["西", str(values[1])]]


def test_grouping_rejects_ambiguous_or_malformed_data(ws):
    for body in (
        "部门,金额\n华北,bad\n",
        "部门,金额\n,2\n",
        "部门,金额,金额\n北,8,9\n",
        "部门,金额\n东,NaN\n",
        "部门,金额\n东,2e100\n",
    ):
        (ws.root / "data.csv").write_text(body, encoding="utf-8")
        with pytest.raises(Problem):
            ws.grouped("data.csv", "部门", "金额")


def test_group_large_precision(ws):
    (ws.root / "data.csv").write_text("部门,金额\n东,1234567890123456789.16\n东,0.04", encoding="utf8")
    assert ws.grouped("data.csv", "部门", "金额")["rows"][1][1] == "1234567890123456789.20"


def test_filename_search_across_blocks_and_real_line_number(ws):
    from harness.reading import LocalFiles

    reader = LocalFiles(ws.root)
    p = ws.root / "长行.log"
    content = (
        "a" * 65534
        + "NeeDLE"
        + "z" * 450000
        + "needle尾部\n"
        + "ß" * 300100
        + "needle第二\n"
        + "empty\nNEEDLE\n"
    )
    p.write_text(content, encoding="utf-8")
    result = reader.search("needle", "长行.log")
    assert not result["truncated"]
    assert [m["line"] for m in result["matches"]] == [1, 2, 4]
    assert all("needle" in m["text"].casefold() for m in result["matches"])
    assert reader.read("长行.log", 3, 1)["text"] == "empty"


@pytest.mark.parametrize("method", ["summarize", "grouped"])
def test_sparse_and_oversized_sheets_cannot_return_partial_totals(ws, method):
    import openpyxl
    from harness.reading import LocalFiles

    table = ws.root / "稀疏.xlsx"
    wb = openpyxl.Workbook()
    wb.active.append(["型号", "金额"])
    wb.active.append(["A", 10])
    wb.active["B5200"] = 120
    wb.save(table)
    read = LocalFiles(ws.root)
    assert read.sheet("稀疏.xlsx", start=5200, rows=1)["rows"] == [["", "120"]]
    fn = getattr(read, method)
    args = ("型号", "金额") if method == "grouped" else ()
    with pytest.raises(Problem, match="5000"):
        fn("稀疏.xlsx", *args)
    (ws.root / "宽表.csv").write_text("型号,金额" + ",x" * 59 + "\nA,10" + ",0" * 59, encoding="utf8")
    with pytest.raises(Problem, match="60"):
        fn("宽表.csv", *args)


def test_misreported_excel_dimensions_and_missing_sheet(ws):
    import zipfile
    import openpyxl

    book = openpyxl.Workbook()
    tab = book.active
    tab.append(["金额", "类别"])
    tab.append([11, "文具"])
    tab.append([24, "电器"])
    book.save(ws.root / "正常.xlsx")
    with (
        zipfile.ZipFile(ws.root / "正常.xlsx") as source,
        zipfile.ZipFile(ws.root / "错维度.xlsx", "w") as dest,
    ):
        for name in source.namelist():
            body = source.read(name)
            if name.endswith("sheet1.xml"):
                body = body.replace(b"A1:B3", b"A1:A1")
            dest.writestr(name, body)
    assert ws.summarize("错维度.xlsx")["numeric"][0]["sum"] == "35"
    with pytest.raises(Problem, match="找不到"):
        ws.sheet("正常.xlsx", sheet="不在这里")
    (ws.root / "损坏.xlsx").write_bytes(b"invalid")
    with pytest.raises(Problem, match="无法读取"):
        ws.sheet("损坏.xlsx")


def test_write_interrupted_by_user_edit_during_flush(ws, monkeypatch):
    import os

    p = ws.root / "race.txt"
    p.write_text("original")
    spec, data, prev, *_ = ws.prepare("write_text", dict(path="race.txt", content="candidate"))
    sync = os.fsync

    def concurrent(fd):
        sync(fd)
        p.write_text("external")

    monkeypatch.setattr(os, "fsync", concurrent)
    with pytest.raises(Problem, match="更改"):
        ws.commit(spec, data, prev)
    assert p.read_text() == "external" and not list(ws.root.glob(".ah-*"))
    assert not ws.store.db.execute("SELECT * FROM undo").fetchall()


def test_undo_failure_preserves_backup_for_retry(ws, monkeypatch):
    import os

    p = ws.root / "race.txt"
    p.write_bytes(b"original")
    ident, _ = edit(ws, path="race.txt", content="candidate")
    with monkeypatch.context() as patch:

        def full(fd):
            raise OSError("disk full")

        patch.setattr(os, "fsync", full)
        with pytest.raises(OSError):
            ws.undo(ident)
    assert not list(ws.root.glob(".ah-*"))
    assert p.read_bytes() == b"candidate"
    ws.undo(ident)
    assert p.read_bytes() == b"original"


def test_empty_original_remains_a_file_on_undo(ws):
    p = ws.root / "empty.txt"
    p.write_bytes(b"")
    ident, _ = edit(ws, path="empty.txt", content="candidate")
    ws.undo(ident)
    assert p.is_file() and not p.read_bytes()


def test_stale_payload_and_postcommit_read_failure(ws, monkeypatch):
    import harness.workspace as mod

    spec, data, prev, *_ = ws.prepare("write_text", dict(path="a.txt", content="candidate"))
    with pytest.raises(Problem, match="确认"):
        ws.commit(spec, b"tampered", prev)
    assert not (ws.root / "a.txt").exists()
    with monkeypatch.context() as patch:
        original = mod.digest

        def fails(path):
            if path.is_file():
                raise OSError("temporary read failure")
            return original(path)

        patch.setattr(mod, "digest", fails)
        result, ident = ws.commit(spec, data, prev)
    assert not result["verified"] and ident
    ws.undo(ident)
    assert not (ws.root / "a.txt").exists()


@pytest.mark.parametrize(("bad", "phrase"), [("=C2*2", "公式没有保存计算结果"), ("#DIV/0!", "包含错误值")])
def test_bad_formula_is_not_a_blank_and_does_not_poison_others(ws, bad, phrase):
    import openpyxl

    wb = openpyxl.Workbook()
    wb.active.append(["类别", "金额", "数量"])
    wb.active.append(["文具", 20, 2])
    wb.active.append(["文具", bad, 4])
    wb.save(ws.root / "有公式.xlsx")
    result = ws.sheet("有公式.xlsx", start=3, rows=1)
    assert phrase in result["rows"][0][1]
    assert "第 3 行第 2 列" in result["issues"][0]["reason"]
    summary = ws.summarize("有公式.xlsx")
    assert [col["sum"] for col in summary["numeric"]] == ["6"]
    assert len(summary["issues"]) == 1
    with pytest.raises(Problem, match=phrase):
        ws.grouped("有公式.xlsx", "类别", "金额")
    assert ws.grouped("有公式.xlsx", "类别", "数量")["rows"][1] == ["文具", 6]


def test_excel_uses_saved_values_but_does_not_execute_formulas(ws):
    import zipfile
    import openpyxl

    wb = openpyxl.Workbook()
    wb.active.append(["金额"])
    wb.active.append([11])
    wb.active.append(["=A2+1"])
    wb.save(ws.root / "公式.xlsx")
    with pytest.raises(Problem, match="重新计算"):
        ws.summarize("公式.xlsx")
    with zipfile.ZipFile(ws.root / "公式.xlsx") as src, zipfile.ZipFile(ws.root / "含缓存.xlsx", "w") as dst:
        for name in src.namelist():
            body = src.read(name)
            if name.endswith("sheet1.xml"):
                # Use an intentionally different saved result to verify the extraction path.
                import re

                body, count = re.subn(rb"</f><v\s*(?:/>|></v>)", b"</f><v>14.5</v>", body)
                assert count == 1
            dst.writestr(name, body)
    assert ws.summarize("含缓存.xlsx")["numeric"][0]["sum"] == "25.5"


@pytest.mark.parametrize(
    ("condition", "total", "matches"),
    [
        ("只统计类别=A 的收入", "29.9", 2),
        ("筛选类别为「蓝 笔」的记录", "5", 1),
        ("类别!=A", "9.2", 2),
        ("只保留收入大于等于 10 的记录", "29.9", 2),
        ("收入<=4.2", "4.2", 1),
        ("收入不超过5的行", "9.2", 2),
        ("收入>19", "19.9", 1),
    ],
)
def test_summary_and_group_use_only_matched_rows(ws, condition, total, matches):
    edit(ws, path="data.csv", content="城市,类别,收入\n武汉,A,19.9\n武汉,B,4.2\n上海,A,10\n北京,蓝 笔,5")
    summary = ws.summarize("data.csv", instruction=condition)
    assert summary["numeric"][0]["sum"] == total
    assert summary["filter"]["matched"] == matches and summary["filter"]["total"] == 4
    group = ws.grouped("data.csv", "城市", "收入", instruction=condition)
    assert group["filter"] == summary["filter"]
    assert sum(float(v) for _, v in group["rows"][1:]) == pytest.approx(float(total))


@pytest.mark.parametrize(
    "condition",
    [
        "只统计类别=A 或 B 的收入合计",
        "只统计类别=A或B的收入合计",
        "收入>15 且 类别=A",
        "类别=C",
        "没有这列=武汉",
        "只统计蓝笔的收入",
        "筛选 4 至 9 元的记录",
        "排除武汉",
        "只统计收入>10万元",
        "类别=A、B",
        "类别=A，城市为上海",
        "类别=A，且收入为10",
        "只计算收入>=0 且 城市为上海的收入",
    ],
)
def test_unresolved_conditions_never_return_an_unfiltered_sum(ws, condition):
    edit(ws, path="data.csv", content="城市,类别,收入\n武汉,A,19.9\n武汉,B,4.2\n上海,A,10")
    with pytest.raises(Problem):
        ws.grouped("data.csv", "城市", "收入", instruction=condition)
    with pytest.raises(Problem):
        ws.summarize("data.csv", instruction=condition)
