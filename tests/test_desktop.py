"""Only inspect a specifically created child window. Never type on the user's desktop."""

import asyncio
import ctypes
import sys
import uuid
import pytest

if sys.platform == "win32":
    import win32gui
    import win32process
    from harness.desktop import Desktop, Input, type_unicode
    from harness.common import Problem
else:
    pytest.skip("需要 Windows 桌面会话", allow_module_level=True)


def test_input_layout_and_abort():
    assert ctypes.sizeof(Input) == 40

    def abort():
        raise Problem("stop")

    with pytest.raises(Problem):
        type_unicode("hello", abort)


@pytest.mark.asyncio
async def test_owned_window_only():
    title = "AH sample " + str(uuid.uuid4())
    code = f"""import tkinter as tk
w=tk.Tk()
w.title({title!r})
w.geometry('275x85+5+5')
w.attributes('-alpha',.015)
tk.Button(w,text='sample control').pack()
w.after(30000,w.destroy)
w.mainloop()"""
    owner = await asyncio.create_subprocess_exec(sys._base_executable, "-c", code)
    try:
        for _ in range(60):
            hwnd = win32gui.FindWindow(None, title)
            if hwnd and win32gui.IsWindowVisible(hwnd):
                break
            await asyncio.sleep(0.1)
        assert hwnd and win32process.GetWindowThreadProcessId(hwnd)[1] == owner.pid
        d = Desktop()
        d.refs = {str(hwnd): dict(window=str(hwnd), title=title, pid=owner.pid)}
        with pytest.raises(Problem):
            d.identify("1234")
        data, pic = await asyncio.to_thread(d.run, "window_image", {"window": str(hwnd)})
        assert pic.startswith("data:image/jpeg;base64,") and data["windowSize"][0] > 100
        a, _ = await asyncio.to_thread(d.run, "inspect_window", {"window": str(hwnd)})
        assert len(a["controls"]) > 0
        d.stop.set()
        with pytest.raises(Problem):
            d.run("desktop_action", {"window": str(hwnd), "action": "type", "text": "blocked"})
    finally:
        if owner.returncode is None:
            owner.terminate()
        await owner.wait()


@pytest.mark.asyncio
async def test_fill_and_activate_without_global_input():
    from pathlib import Path
    import json

    item = None
    owner = await asyncio.create_subprocess_exec(
        sys.executable, str(Path(__file__).with_name("window_fixture.py")), stdout=asyncio.subprocess.PIPE
    )
    try:
        item = json.loads(await asyncio.wait_for(owner.stdout.readline(), 10))
        ref = item["window"]
        assert win32process.GetWindowThreadProcessId(int(ref))[1] == item["pid"]
        d = Desktop()
        d.refs = {ref: item}

        async def get():
            snap, _ = await asyncio.to_thread(d.run, "inspect_window", {"window": ref})
            return {
                c["type"]: c for c in snap["controls"] if c["type"] == "EditControl" or c["name"] == "AH verify"
            }

        a = await get()
        assert "EditControl" in a and "ButtonControl" in a
        args = dict(window=ref, action="fill", id=a["EditControl"]["id"], text="仅测试控件")
        result, _ = await asyncio.to_thread(d.run, "control_action", args)
        assert result["verified"]
        with pytest.raises(Problem):
            d.control(args)
        updated = await get()
        assert updated["EditControl"]["value"] == "仅测试控件"
        await asyncio.to_thread(
            d.run, "control_action", dict(window=ref, id=updated["ButtonControl"]["id"], action="invoke")
        )
        await asyncio.sleep(0.25)
        assert (await get())["EditControl"]["value"] == "confirmed"
    finally:
        if (
            item
            and win32gui.IsWindow(int(item["window"]))
            and win32gui.GetWindowText(int(item["window"])) == item["title"]
        ):
            win32gui.PostMessage(int(item["window"]), 16, 0, 0)
            await asyncio.sleep(0.2)
        if owner.returncode is None:
            owner.terminate()
        await owner.wait()


def test_service_thread_closes_cleanly(tmp_path):
    from app import Bridge
    from unittest.mock import patch

    from harness.service import Service

    def create(home, **kwargs):
        return Service(home, folder=tmp_path / "models", **kwargs)

    with patch("harness.service.Service", create):
        bridge = Bridge(tmp_path / "data", smoke=True)
        try:
            assert bridge.rpc("state", {})["ok"]
            assert bridge.rpc("sessionPage", {"q": "搜一下"})["ok"]
        finally:
            bridge._close()
    assert bridge._loop.is_closed() and not bridge._thread.is_alive()
    bridge._close()
    bridge._stop()
    assert not bridge.rpc("state", {})["ok"]


def test_uia_uses_one_apartment_across_request_threads():
    from concurrent.futures import ThreadPoolExecutor
    import threading
    from harness.uia_worker import run_uia

    def thread_info(ui):
        kind = ctypes.c_int()
        qualifier = ctypes.c_int()
        assert ctypes.windll.ole32.CoGetApartmentType(ctypes.byref(kind), ctypes.byref(qualifier)) == 0
        return threading.get_ident(), kind.value

    def rejected(ui):
        raise Problem("模拟失效控件")

    with ThreadPoolExecutor(max_workers=4) as pool:
        threads = list(pool.map(lambda _: run_uia(thread_info), range(12)))
    assert len(set(threads)) == 1 and threads[0][1] == 1  # APTTYPE_MTA
    assert threads[0][0] != threading.get_ident()
    with pytest.raises(Problem, match="模拟失效控件"):
        run_uia(rejected)
    assert run_uia(thread_info) == threads[0]
