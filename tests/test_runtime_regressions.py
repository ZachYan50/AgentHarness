"""Lifecycle, lossless transfers and short deterministic tasks."""

import asyncio
import hashlib
import threading
from unittest.mock import AsyncMock

import httpx
import pytest

from harness import hub
from harness.common import Problem
from harness.market import Market
from harness.service import Service
from harness.transfer import Transfer
from harness.workspace import Workspace
from tests.test_hub import tiny_gguf
from tests.test_market import row


def service(folder):
    models = folder / "models"
    models.mkdir()
    (models / "test.gguf").write_bytes(tiny_gguf())
    return Service(folder / "data", models, folder / "work")


@pytest.mark.asyncio
async def test_immediate_stop_is_observable_and_releases_runner(tmp_path):
    app = service(tmp_path)
    try:
        app.engine.load = AsyncMock(side_effect=AssertionError("must not load"))
        sid = await app.api("send", {"text": "帮我写封信", "mode": "chat"})
        runner = app.runner
        app.stop()
        app.stop()
        await runner.task
        assert [e["kind"] for e in app.db.events(sid)] == ["user", "stop"]
        app.engine.load.assert_not_awaited()
        assert not app.active and app.runner is None and runner.desktop.stop.is_set()
    finally:
        await app.close()


@pytest.mark.asyncio
async def test_dialog_does_not_allow_a_racing_turn_or_setting(tmp_path):
    app = service(tmp_path)
    started = asyncio.Event()
    release = asyncio.Event()

    async def dialog(*args):
        started.set()
        await release.wait()
        return ""

    app.dialog = dialog
    try:
        work = asyncio.create_task(app.api("workspace", {}))
        await asyncio.wait_for(started.wait(), 3)
        for method, data in (("prefs", {"ctx": 8192}), ("send", {"text": "hello"}), ("unload", {})):
            with pytest.raises(Problem, match="等待"):
                await app.api(method, data)
        assert not (await app.api("pulse", {}))["live"]
        assert not app.db.sessions()
        release.set()
        await work
        assert (await app.api("prefs", {"ctx": 8192}))["settings"]["ctx"] == 8192
    finally:
        release.set()
        await app.close()


@pytest.mark.asyncio
async def test_shutdown_waits_for_loader(tmp_path):
    app = service(tmp_path)
    entered, done = asyncio.Event(), asyncio.Event()

    async def load(*args):
        try:
            entered.set()
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            done.set()

    app.load = load
    work = asyncio.create_task(app.api("load", {}))
    await asyncio.wait_for(entered.wait(), 3)
    await app.close()
    assert done.is_set() and work.done() and not app.loading and app._changing is None
    with pytest.raises(Problem, match="关闭"):
        await app.api("state", {})


@pytest.mark.asyncio
async def test_small_model_direct_table_and_approval(tmp_path):
    app = service(tmp_path)
    try:
        app.engine.load = AsyncMock(side_effect=AssertionError("not needed"))
        (app.workspace / "销售记录.csv").write_text(
            "类别,金额\n零食,12.35\n饮料,10\n零食,-1.05\n", encoding="utf-8"
        )
        sid = await app.api("send", dict(mode="read", text="销售记录.csv 的金额合计是多少？"))
        await app.runner.task
        assert "21.30" in app.db.events(sid)[-1]["text"]
        sid = await app.api(
            "send", dict(mode="write", text="把 销售记录.csv 按类别分组，统计金额合计，保存为 汇总.xlsx。")
        )
        runner = app.runner
        async with asyncio.timeout(5):
            while not runner.live["pending"] and not runner.task.done():  # noqa: ASYNC110
                await asyncio.sleep(0.01)
        req = runner.live["pending"]
        assert req and not (app.workspace / "汇总.xlsx").exists()
        assert req["args"]["rows"][1:] == [["零食", 11.3], ["饮料", 10]]
        await app.api("approve", {"sid": sid, "token": req["token"], "allow": True})
        await runner.task
        app.engine.load.assert_not_awaited()
        assert Workspace(app.workspace, app.db, sid).sheet("汇总.xlsx")["rows"][1:] == [
            ["零食", "11.3"],
            ["饮料", "10"],
        ]
        action = next(e for e in app.db.events(sid) if e.get("undoId"))
        assert action["approved"]
        await app.api("undo", dict(sid=sid, id=action["undoId"]))
        assert not (app.workspace / "汇总.xlsx").exists()
    finally:
        await app.close()


@pytest.mark.asyncio
async def test_same_hub_request_has_one_reader_and_cancellation_is_local(tmp_path, monkeypatch):
    pending = asyncio.Event()
    release = asyncio.Event()
    requests = []

    async def handler(req):
        requests.append(req)
        pending.set()
        await release.wait()
        return httpx.Response(200, json=[row(), row()])

    c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(hub, "client", lambda: c)
    market = Market(hub.Hub(tmp_path), None)
    try:
        a = asyncio.create_task(market.browse({}))
        b = asyncio.create_task(market.browse({}))
        await asyncio.wait_for(pending.wait(), 3)
        a.cancel()
        with pytest.raises(asyncio.CancelledError):
            await a
        release.set()
        assert len((await b)["items"]) == 1
        assert len(requests) == 1
        await market.browse({"refresh": True})
        assert len(requests) == 2
    finally:
        await market.close()
    assert c.is_closed and not market._pending


def transfer(folder, payload):
    return Transfer(
        folder,
        dict(
            name="test.gguf",
            path="files/test.gguf",
            repo="sample/test",
            bytes=len(payload),
            sha=hashlib.sha256(payload).hexdigest(),
            revision="d" * 40,
        ),
        4,
    )


def mock(handler):
    return lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "header", ["", "bytes 1-7/100", "bytes 300-299/1600", "bytes 300-999/3000", "bytes 300-700/*"]
)
async def test_wrong_range_keeps_prefix(tmp_path, header):
    payload = tiny_gguf()
    item = transfer(tmp_path, payload)
    item.staging.write_bytes(payload[:300])

    def handler(req):
        assert req.headers["range"] == "bytes=300-"
        return httpx.Response(206, headers={"content-range": header}, content=payload[300:])

    with pytest.raises(Problem, match="续传"):
        await item.run(mock(handler))
    assert item.staging.read_bytes() == payload[:300] and not item.dest.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("mismatch", [True, False])
async def test_missing_range_never_truncates_valid_prefix(tmp_path, mismatch):
    payload = tiny_gguf() + bytes(900000)
    item = transfer(tmp_path, payload)
    item.staging.write_bytes(payload[:610000])

    def handler(req):
        assert req.headers["range"] == "bytes=610000-"
        return httpx.Response(200, content=b"z" + payload[1:] if mismatch else payload)

    if mismatch:
        with pytest.raises(Problem, match="不符"):
            await item.run(mock(handler))
        assert item.staging.read_bytes() == payload[:610000] and not item.dest.exists()
    else:
        assert (await item.run(mock(handler))).read_bytes() == payload
        assert not item.staging.exists()


@pytest.mark.asyncio
async def test_cancel_hash_keeps_verified_size_for_retry(tmp_path):
    payload = tiny_gguf()
    item = transfer(tmp_path, payload)
    item.staging.write_bytes(payload)
    started = threading.Event()
    exited = threading.Event()

    def slow(stop):
        started.set()
        stop.wait(3)
        exited.set()

    item._hash = slow
    task = asyncio.create_task(item.run(None))
    assert await asyncio.to_thread(started.wait, 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert exited.is_set() and item.staging.read_bytes() == payload and not item.dest.exists()
    assert (await transfer(tmp_path, payload).run(None)).read_bytes() == payload


@pytest.mark.asyncio
async def test_interrupted_download_resumes_without_redownloading(tmp_path):
    payload = tiny_gguf() + bytes(1050000)
    item = transfer(tmp_path, payload)

    class Partial(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield payload[:600000]
            raise httpx.ReadError("test")

    with pytest.raises(Problem, match="中断"):
        await item.run(mock(lambda req: httpx.Response(200, stream=Partial())))
    offset = item.staging.stat().st_size
    assert 0 < offset < len(payload) and item.staging.read_bytes() == payload[:offset]

    def resume(req):
        assert req.headers["range"] == f"bytes={offset}-"
        return httpx.Response(
            206,
            content=payload[offset:],
            headers={"content-range": f"bytes {offset}-{len(payload) - 1}/{len(payload)}"},
        )

    assert (await item.run(mock(resume))).read_bytes() == payload


@pytest.mark.asyncio
async def test_model_scan_refreshes_inference_and_preserves_text(tmp_path):
    app = service(tmp_path)
    aux = tmp_path / "mmproj.gguf"
    try:
        aux.write_bytes(tiny_gguf(name="Projector"))
        app.library.projector(str(aux))
        selected = app.library.selected
        assert selected["vision"] and selected["mmRevision"]
        app.engine.loaded = selected["id"]
        await app.api("scan", {})
        assert app.engine.loaded == selected["id"]
        aux.write_bytes(tiny_gguf(name="ProjectorChanged"))
        app.engine.runtime = aux  # only the existence check is needed
        with pytest.raises(Problem, match="视觉投影文件已改变"):
            await app.engine._validate(selected, app.prefs)
        await app.api("scan", {})
        assert not app.engine.loaded and app.library.selected["mmRevision"] != selected["mmRevision"]
        aux.unlink()
        await app.api("scan", {})
        model = app.library.selected
        assert not model["vision"] and not model.get("mm") and model["missingProjector"] == str(aux)
        app.engine.runtime = tmp_path / "models/test.gguf"
        assert await app.engine._validate(model, app.prefs) == model["bytes"]
        aux.write_bytes(tiny_gguf(name="Projector"))
        await app.api("scan", {})
        assert app.library.selected["vision"]
        app.engine.loaded = model["id"]
        app.engine.runtime.unlink()
        await app.api("scan", {})
        assert not app.engine.loaded and not app.library.selected
    finally:
        await app.close()


@pytest.mark.asyncio
async def test_laptop_with_fewer_cores_can_still_change_preferences(tmp_path, monkeypatch):
    from harness.store import Store

    db = Store(tmp_path / "data")
    db.put("prefs", {"threads": 24, "mode": "read"})
    db.close()
    monkeypatch.setattr("harness.service.os.cpu_count", lambda: 2)
    app = service(tmp_path)
    try:
        assert app.prefs["threads"] == 2
        assert (await app.api("prefs", {"theme": "dark"}))["settings"]["mode"] == "read"
    finally:
        await app.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["allow", "refuse", "conflict", "steps"])
async def test_explicit_moves_keep_individual_approval_and_undo(tmp_path, scenario):
    app = service(tmp_path)
    src1 = app.workspace / "一月.txt"
    src2 = app.workspace / "二月.txt"
    keep = app.workspace / "说明.txt"
    out = app.workspace / "归档"
    for path in (src1, src2, keep):
        path.write_bytes(path.name.encode())
    if scenario == "conflict":
        out.mkdir()
        (out / src2.name).write_bytes(b"keep")
    try:
        app.prefs.update(autoNew=True, steps=2 if scenario == "steps" else 8)
        app.engine.load = AsyncMock(side_effect=AssertionError("deterministic move"))
        sid = await app.api(
            "send",
            dict(
                mode="write",
                text="把 一月.txt 和 二月.txt 都移动到 归档 目录，保持原名，保留 说明.txt 在原处。",
            ),
        )
        runner = app.runner
        pending = []
        async with asyncio.timeout(12):
            while not runner.task.done():
                req = runner.live["pending"]
                if req and req["token"] not in pending:
                    assert req["name"] == "move_file"
                    assert (app.workspace / req["args"]["path"]).exists()
                    pending.append(req["token"])
                    await app.api(
                        "approve",
                        dict(
                            sid=sid, token=req["token"], allow=not (scenario == "refuse" and len(pending) > 1)
                        ),
                    )
                await asyncio.wait({runner.task}, timeout=0.01)
        logs = app.db.events(sid)
        app.engine.load.assert_not_awaited()
        undos = [x["undoId"] for x in logs if x.get("undoId")]
        if scenario in ("steps", "conflict"):
            assert not undos and not pending and logs[-1]["kind"] == "error"
            assert "冲突" in logs[-1]["text"] or "步骤" in logs[-1]["text"]
        else:
            assert len(pending) == 2 and not src1.exists()
            assert (out / src1.name).read_bytes() == src1.name.encode()
            assert keep.exists()
            if scenario == "refuse":
                assert src2.exists() and len(undos) == 1 and logs[-1]["kind"] == "stop"
            else:
                assert not src2.exists() and len(undos) == 2 and logs[-1]["computed"]
            for ident in reversed(undos):
                await app.api("undo", dict(sid=sid, id=ident))
        for path in (src1, src2, keep):
            assert path.read_bytes() == path.name.encode()
        if scenario == "conflict":
            assert (out / src2.name).read_bytes() == b"keep"
    finally:
        await app.close()
