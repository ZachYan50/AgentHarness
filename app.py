"""AgentHarness desktop entry point (Windows / WebView2). No UI HTTP server."""

from __future__ import annotations

import asyncio
import ctypes
import secrets
import win32api
import win32event
import win32gui
import sys
import tempfile
import threading
from pathlib import Path

from harness.common import ROOT, HOME, Problem, clean


def page_html():
    folder = ROOT / "ui" / "dist"
    js = (folder / "app.js").read_text(encoding="utf8").replace("</script", r"<\/script")
    css = "\n".join(f.read_text(encoding="utf8") for f in folder.glob("*.css"))
    nonce = secrets.token_hex(16)
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">
      <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'nonce-{nonce}' 'unsafe-eval';
       style-src 'unsafe-inline'; img-src data:; font-src data:; connect-src 'none'; form-action 'none'; base-uri 'none'">
      <meta name="viewport" content="width=device-width, initial-scale=1.0">
      <style>{css}</style></head><body><div id="root"></div><script nonce="{nonce}">window.addEventListener("error",e=>window._err=e.message+" at "+e.lineno);</script><script nonce="{nonce}" type="module">{js}</script></body></html>"""


class Bridge:
    def __init__(self, base, smoke=False):
        self._loop = asyncio.new_event_loop()
        self._closing = threading.Event()
        self._thread = threading.Thread(target=self._run_loop, name="harness-service", daemon=True)
        self._thread.start()
        self._window = None
        try:
            self._app = self._wait(self._init(base, smoke))
        except BaseException:
            self._shutdown()
            raise

    def _run_loop(self):
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_forever()
        finally:
            pending = asyncio.all_tasks(self._loop)
            for task in pending:
                task.cancel()
            if pending:
                self._loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            self._loop.run_until_complete(self._loop.shutdown_asyncgens())
            self._loop.run_until_complete(self._loop.shutdown_default_executor(timeout=1))
            self._loop.close()

    def _shutdown(self):
        self._closing.set()
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(2)

    async def _init(self, base, smoke):
        from harness.service import Service

        app = Service(base, workspace=base.parent / "workspace") if smoke else Service(base)
        app.pick = self._pick
        return app

    def _pick(self, kind, folder):
        import webview

        opts = {}
        if kind == "exe":
            opts["file_types"] = ("Windows 程序 (*.exe)",)
        if kind == "model":
            opts["file_types"] = ("GGUF 模型 (*.gguf)",)
        selected = self._window.create_file_dialog(
            webview.FileDialog.FOLDER if kind == "folder" else webview.FileDialog.OPEN,
            directory=folder if Path(folder).is_dir() else "",
            allow_multiple=False,
            **opts,
        )
        return selected[0] if selected else None

    def _wait(self, coro, timeout=None):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    def rpc(self, method, data):
        try:
            if self._closing.is_set():
                raise Problem("应用正在关闭。")
            if not isinstance(data, dict) or not isinstance(method, str):
                raise Problem("请求格式错误。")
            return {"ok": True, "value": self._wait(self._app.api(method, data))}
        except (Problem, OSError, ValueError) as exc:
            return {"ok": False, "error": clean(str(exc))[:400]}
        except Exception as exc:
            return {"ok": False, "error": f"操作失败（{type(exc).__name__}），请重试。"}

    def _close(self):
        if self._closing.is_set():
            return
        self._closing.set()
        try:
            self._wait(self._app.close(), 8)
        finally:
            self._app.engine.terminate()
            self._shutdown()

    def _stop(self):
        if not self._closing.is_set():
            self._loop.call_soon_threadsafe(self._app.stop)


def main():
    smoke = "--smoke" in sys.argv
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("AgentHarness.Local.Desktop")
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(-4)
    except Exception:
        pass
    _instance = None
    if not smoke:
        _instance = win32event.CreateMutex(None, False, "Local\\AgentHarnessDesktop")
        if win32api.GetLastError() == 183:
            hwnd = win32gui.FindWindow(None, "AgentHarness")
            if hwnd:
                try:
                    win32gui.ShowWindow(hwnd, 9)
                    win32gui.SetForegroundWindow(hwnd)
                except Exception:
                    win32gui.FlashWindow(hwnd, True)
            return 0
    # A second launch can focus the existing window without importing the UI
    # and inference stack again.
    import webview
    from harness.desktop import hotkey

    temp = tempfile.TemporaryDirectory(prefix="ah_ui_test_") if smoke else None
    home = Path(temp.name) / "test" if temp else HOME
    bridge = Bridge(home, smoke)
    if not smoke:
        threading.Thread(
            target=hotkey, args=(bridge._stop, lambda: setattr(bridge._app, "hotkey", True)), daemon=True
        ).start()
    webview.settings["ALLOW_FILE_URLS"] = False
    window = webview.create_window(
        "AgentHarness",
        html=page_html(),
        js_api=bridge,
        width=1230,
        height=820,
        min_size=(850, 600),
        text_select=True,
        zoomable=True,
        hidden=smoke,
        background_color="#FAFAF8",
    )
    bridge._window = window

    def flash():
        try:
            hwnd = window.native.Handle.ToInt64()
            if win32gui.GetForegroundWindow() != hwnd:
                win32gui.FlashWindow(hwnd, True)
        except Exception:
            pass

    bridge._app.attention = flash

    def restrict():
        booting = True

        def guard(sender, args):
            nonlocal booting
            uri = str(args.Uri)
            if smoke:
                print("Navigation", uri[:32])
            if booting and (uri == "about:blank" or uri.startswith("data:text/html")):
                booting = False
                return
            args.Cancel = True

        ctrl = window.native.webview
        ctrl.NavigationStarting += guard
        if hasattr(ctrl, "AllowExternalDrop"):
            ctrl.AllowExternalDrop = False

    window.events.before_show += restrict
    status = []

    def check():
        try:
            for _ in range(100):
                if window.evaluate_js("!!document.querySelector('[data-application]')"):
                    if "--verify-tools" in sys.argv:
                        from harness.selfcheck import verify_tools

                        result_code = bridge._wait(
                            verify_tools(bridge._app, window.native.Handle.ToInt64()), 60
                        )
                        if result_code:
                            status.append(result_code)
                            return
                    if "--verify-models" in sys.argv or "--verify-gpu" in sys.argv:
                        probe = bridge.rpc("state", {})
                        if not probe["ok"] or not probe["value"]["models"]:
                            status.append("MISSING_MODELS")
                            break
                        for item in probe["value"]["models"]:
                            if not bridge.rpc("select", {"id": item["id"]})["ok"]:
                                status.append("SELECT_FAILED")
                                return
                            result = bridge.rpc("diagnose", {})
                            if not result["ok"] or not result["value"]["ok"]:
                                status.append("INFERENCE_FAILED")
                                return
                            if "--verify-gpu" in sys.argv:
                                state = bridge.rpc("state", {})
                                engine = state.get("value", {}).get("engine", {})
                                if (
                                    engine.get("backend") != "vulkan"
                                    or not engine.get("device")
                                    or not 0 < engine.get("layers", 0) <= engine.get("layerTotal", 0)
                                ):
                                    status.append("GPU_INACTIVE")
                                    return
                            bridge.rpc("unload", {})
                        if not bridge.rpc("sample", {})["ok"]:
                            status.append("SAMPLE_FAILED")
                            return
                    status.append("UI_READY")
                    break
                threading.Event().wait(0.12)
            if not status:
                status.append(
                    str(
                        window.evaluate_js(
                            "JSON.stringify({title:document.title,len:document.documentElement.outerHTML.length,text:document.body.innerText.slice(0,160),root:!!document.getElementById('root'),bridge:!!window.pywebview,error:window._err})"
                        )
                    )
                )
        except Exception as exc:
            status.append(type(exc).__name__)
        finally:
            window.destroy()

    if smoke:
        window.events.loaded += check
    try:
        webview.start(gui="edgechromium", private_mode=True, storage_path=str(home / "view"))
    finally:
        bridge._close()
        if temp:
            temp.cleanup()
    if smoke:
        print(status)
        if status and isinstance(status[0], int):
            return status[0]
        return (
            0
            if "UI_READY" in status
            else (
                {"INFERENCE_FAILED": 3, "MISSING_MODELS": 4, "SAMPLE_FAILED": 5}.get(status[0], 1)
                if status
                else 1
            )
        )
    return 0


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    try:
        sys.exit(main())
    except Exception as exc:
        if "--smoke" in sys.argv or not getattr(sys, "frozen", False):
            raise
        ctypes.windll.user32.MessageBoxW(
            0,
            f"无法启动桌面客户端。请保留完整程序目录，确认 Windows WebView2 可用。\n{type(exc).__name__}：{clean(str(exc))[:240]}",
            "AgentHarness",
            16,
        )
        sys.exit(1)
