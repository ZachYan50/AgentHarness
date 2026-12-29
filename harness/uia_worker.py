"""Keep Windows UI Automation's cached client on one non-UI MTA thread."""

from __future__ import annotations

import atexit
import queue
import threading
from concurrent.futures import Future

from .common import Problem

_jobs = queue.SimpleQueue()
_guard = threading.Lock()
_owner: threading.Thread | None = None


def _execute(ui, job):
    fn, args, result = job
    if not result.set_running_or_notify_cancel():
        return
    try:
        value = fn(ui, *args)
    except Problem as exc:
        # A traceback can keep a COM pointer alive on the receiving thread.
        result.set_result((False, str(exc)))
    except Exception as exc:
        result.set_result((False, f"无法读取或操作窗口控件（{type(exc).__name__}）。请重新查看窗口。"))
    else:
        result.set_result((True, value))


def _serve(com, started):
    try:
        com.CoInitializeEx(com.COINIT_MULTITHREADED)
    except Exception:
        started.set_result(False)
        return
    try:
        import uiautomation as ui

        started.set_result(True)
        while True:
            job = _jobs.get()
            if job is None:
                break
            _execute(ui, job)
            del job
        # The pinned uiautomation release owns a process-wide COM singleton.
        # Release it on its owner before CoUninitialize.
        from uiautomation import uiautomation as impl

        impl._AutomationClient._instance = None
    finally:
        if not started.done():
            started.set_result(False)
        com.CoUninitialize()


def _close():
    if _owner and _owner.is_alive():
        _jobs.put(None)
        _owner.join(timeout=2)


def run_uia(fn, *args):
    """Run a synchronous control query or action. Return only plain Python data."""
    global _owner
    with _guard:
        if _owner is None or not _owner.is_alive():
            # comtypes initializes its importing thread as STA. Import before
            # starting our COM owner so it can explicitly request the MTA.
            import comtypes

            ready = Future()
            _owner = threading.Thread(
                target=_serve, args=(comtypes, ready), daemon=True, name="AgentHarness-UIA"
            )
            _owner.start()
            atexit.register(_close)
            if not ready.result(timeout=10):
                raise Problem("无法初始化 Windows 辅助功能。")
        result = Future()
        _jobs.put((fn, args, result))
    try:
        ok, value = result.result(timeout=18)
    except TimeoutError:
        result.cancel()
        raise Problem("窗口控件响应超时。请先检查窗口状态。") from None
    if not ok:
        raise Problem(value)
    return value
