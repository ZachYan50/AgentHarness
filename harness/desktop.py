"""Windows tools. Window references are per-run. No clipboard or global screen capture."""

from __future__ import annotations

import base64
import ctypes as ct
import io
import os
import threading
import subprocess
from pathlib import Path
import time
from ctypes import wintypes as wt

import win32api
import win32con as wc
import win32gui as gui
import win32process

from .common import Problem, clip
from .uia_worker import run_uia

user32 = ct.windll.user32
KEYS = {
    "enter": 13,
    "tab": 9,
    "backspace": 8,
    "esc": 27,
    "up": 38,
    "down": 40,
    "left": 37,
    "right": 39,
    "home": 36,
    "end": 35,
    "space": 32,
    "pagedown": 34,
    "pageup": 33,
    "delete": 46,
    "ctrl": 17,
    "alt": 18,
    "shift": 16,
    **{chr(i).lower(): i for i in range(65, 91)},
}
SHORTCUTS = [
    "enter",
    "tab",
    "shift+tab",
    "esc",
    "up",
    "down",
    "left",
    "right",
    "home",
    "end",
    "space",
    "pagedown",
    "pageup",
    "backspace",
    "delete",
    "ctrl+a",
    "ctrl+s",
    "ctrl+f",
    "ctrl+z",
    "ctrl+y",
    "ctrl+home",
    "ctrl+end",
    "ctrl+n",
    "ctrl+o",
    "ctrl+enter",
    "shift+enter",
    "alt+left",
]


class Key(ct.Structure):
    _fields_ = [
        ("vk", wt.WORD),
        ("scan", wt.WORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("extra", ct.c_size_t),
    ]


class Payload(ct.Union):
    _fields_ = [("ki", Key), ("padding", ct.c_byte * (32 if ct.sizeof(ct.c_void_p) == 8 else 24))]


class Input(ct.Structure):
    _fields_ = [("type", wt.DWORD), ("payload", Payload)]


def type_unicode(text, check):
    raw = text.encode("utf-16-le")
    for i in range(0, len(raw), 2):
        check()
        v = int.from_bytes(raw[i : i + 2], "little")
        events = (Input * 2)(Input(1, Payload(ki=Key(0, v, 4, 0, 0))), Input(1, Payload(ki=Key(0, v, 6, 0, 0))))
        if user32.SendInput(2, events, ct.sizeof(Input)) != 2:
            raise Problem("操作系统拒绝键盘输入。")


def inspect_controls(hwnd, bounds, expected=None, args=None, stop=None):
    """Refresh UIA identities for every operation. Do not move the pointer for pattern actions."""
    return run_uia(_enumerate_controls, hwnd, bounds, expected, args, stop)


def _can_type(ui):
    control = ui.GetFocusedControl()
    return bool(control and not control.IsPassword)


def _enumerate_controls(ui, hwnd, bounds, expected, args, stop):
    x, y, _, _ = bounds
    rows, refs = [], {}
    root = ui.ControlFromHandle(hwnd)
    if not root:
        raise Problem("无法读取该窗口的辅助功能树。")
    for ix, (c, _) in enumerate(ui.WalkControl(root, maxDepth=10)):
        if ix > 700 or len(rows) >= 140:
            break
        if stop is not None and stop.is_set():
            raise Problem("任务已停止。")
        try:
            if c.IsOffscreen or c.IsPassword:
                continue
            r = c.BoundingRectangle
            label = clip(c.Name or "", 120)
            kind = c.ControlTypeName
            if (
                r.width() <= 0
                or r.height() <= 0
                or (not label and kind not in ("EditControl", "DocumentControl"))
            ):
                continue
            row = dict(
                id=len(rows) + 1,
                type=kind,
                name=label,
                x=(r.left + r.right) // 2 - x,
                y=(r.top + r.bottom) // 2 - y,
            )
            if kind == "EditControl":
                try:
                    row["value"] = clip(c.GetValuePattern().Value, 180)
                except Exception:
                    pass
            identifier = (tuple(c.GetRuntimeId()), kind, label, c.ProcessId)
        except Exception:
            continue
        if expected is not None:
            if identifier != expected[0]:
                continue
            if not c.IsEnabled or c.IsPassword or row.get("value") != expected[1].get("value"):
                raise Problem("控件状态已改变，需重新读取。")
            if stop.is_set():
                raise Problem("任务已停止。")
            if args["action"] == "fill":
                value = args.get("text", "")
                if not value or kind != "EditControl":
                    raise Problem("请选择普通可编辑输入框并填写 text。")
                pattern = c.GetValuePattern()
                if not pattern or pattern.IsReadOnly:
                    raise Problem("控件不允许输入。")
                pattern.SetValue(value)
                if pattern.Value != value:
                    raise Problem("输入已发送，但控件回读不一致。请重新检查。")
                return {"result": "已填写并核对输入框内容。", "verified": True}
            if kind not in ("ButtonControl", "HyperlinkControl", "MenuItemControl", "SplitButtonControl"):
                raise Problem("只允许激活按钮、链接或菜单项。")
            pattern = c.GetInvokePattern()
            if not pattern:
                raise Problem("该控件不支持直接激活。")
            pattern.Invoke()
            return {"result": "已请求激活控件，请重新查看窗口核对结果。"}
        rows.append(row)
        if identifier[0]:
            refs[row["id"]] = (identifier, row)
    if expected is not None:
        raise Problem("控件已失效，请重新观察窗口。")
    return rows, refs


def capture(hwnd, w, h):
    if min(w, h) < 1 or w * h > 26000000:
        raise Problem("窗口尺寸超出限制。")
    from contextlib import ExitStack

    import win32ui
    from PIL import Image

    with ExitStack() as cleanup:
        dc = gui.GetWindowDC(hwnd)
        cleanup.callback(gui.ReleaseDC, hwnd, dc)
        source = win32ui.CreateDCFromHandle(dc)
        cleanup.callback(source.DeleteDC)
        dest = source.CreateCompatibleDC()
        cleanup.callback(dest.DeleteDC)
        bmp = win32ui.CreateBitmap()
        bmp.CreateCompatibleBitmap(source, w, h)
        cleanup.callback(gui.DeleteObject, bmp.GetHandle())
        prev = dest.SelectObject(bmp)
        cleanup.callback(dest.SelectObject, prev)
        if not user32.PrintWindow(wt.HWND(hwnd), wt.HDC(dest.GetSafeHdc()), 2):
            raise Problem("该程序不允许截取窗口。")
        img = Image.frombuffer("RGB", (w, h), bmp.GetBitmapBits(True), "raw", "BGRX", 0, 1)
        img.thumbnail((1440, 1100))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=86)
        return {
            "windowSize": [w, h],
            "imageSize": list(img.size),
            "hint": "输入坐标是窗口原始像素，相对窗口左上角。请按 windowSize/imageSize 比例换算。",
        }, "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


BUILTIN_APPS = {
    "记事本": "System32/notepad.exe",
    "计算器": "System32/calc.exe",
    "画图": "System32/mspaint.exe",
    "资源管理器": "explorer.exe",
}


def launch_target(name, apps):
    if name in BUILTIN_APPS:
        path = Path(os.environ["SystemRoot"]) / BUILTIN_APPS[name]
    else:
        raw = next((x["path"] for x in apps if x["name"] == name), None)
        if not raw:
            raise Problem("请从已登记的应用名称中选择。")
        path = Path(raw)
    if (
        not path.is_absolute()
        or str(path).startswith("\\\\")
        or path.is_symlink()
        or path.suffix.lower() != ".exe"
        or not path.is_file()
        or "agentharness" in path.name.lower()
    ):
        raise Problem("应用路径不可用，请在工具权限中重新添加。")
    return str(path.resolve())


def launch(name, path, workspace):
    from .extensions import safe_env

    cmd = [path]
    if name == "资源管理器":
        cmd.append(str(workspace))
    subprocess.Popen(
        cmd,
        cwd=Path(path).parent,
        env=safe_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    time.sleep(0.9)
    return {"application": name, "status": "已请求启动，请通过 list_windows 确认窗口是否出现。"}


class Desktop:
    def __init__(self, scoped=None):
        self.scoped = dict(scoped) if scoped else None
        self.refs = {}
        self.controls = {}
        self.stop = threading.Event()

    def windows(self):
        if self.scoped:
            ref = self.scoped["window"]
            self.refs = {ref: self.scoped}
            return [self.identify(ref)]
        found = {}

        def visit(hwnd, _):
            if not gui.IsWindowVisible(hwnd) or gui.GetClassName(hwnd) in (
                "Progman",
                "WorkerW",
                "Shell_TrayWnd",
            ):
                return True
            title = gui.GetWindowText(hwnd)
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            if title and pid != os.getpid() and "AgentHarness" not in title and len(found) < 70:
                found[str(hwnd)] = {"window": str(hwnd), "title": clip(title, 180), "pid": pid}
            return True

        gui.EnumWindows(visit, None)
        self.refs = found
        return list(found.values())

    def identify(self, ref):
        item = self.refs.get(ref)
        if not item or (self.scoped and item != self.scoped):
            raise Problem("请用 list_windows 获取允许操作的窗口编号。")
        hwnd = int(ref)
        if (
            not gui.IsWindow(hwnd)
            or win32process.GetWindowThreadProcessId(hwnd)[1] != item["pid"]
            or clip(gui.GetWindowText(hwnd), 180) != item["title"]
            or not gui.IsWindowVisible(hwnd)
        ):
            raise Problem("窗口已变化，请重新列出窗口并确认。")
        return item

    def control(self, args):
        self.identify(args["window"])
        item = self.controls.get(args["window"], {}).get(args["id"])
        if not item:
            raise Problem("请先读取窗口，选择最新控件编号。")
        return item

    def run(self, name, args):
        if self.stop.is_set():
            raise Problem("已停止。")
        if name == "list_windows":
            return self.windows(), None
        ref = args["window"]
        self.identify(ref)
        hwnd = int(ref)
        if gui.IsIconic(hwnd):
            if name != "desktop_action":
                raise Problem("窗口已最小化，请先执行 focus。")
            gui.ShowWindow(hwnd, wc.SW_RESTORE)
        left, top, right, bottom = bounds = gui.GetWindowRect(hwnd)
        w, h = right - left, bottom - top
        if name == "inspect_window":
            controls, self.controls[ref] = inspect_controls(hwnd, bounds, stop=self.stop)
            return dict(size=[w, h], controls=controls), None
        if name == "control_action":
            expected = self.control(args)
            self.controls.pop(ref, None)
            return inspect_controls(hwnd, bounds, expected, args, self.stop), None
        if name == "window_image":
            return capture(hwnd, w, h)
        try:
            gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
        time.sleep(0.18)

        def check():
            if (
                self.stop.is_set()
                or gui.GetForegroundWindow() != hwnd
                or not gui.IsWindow(hwnd)
                or win32process.GetWindowThreadProcessId(hwnd)[1] != self.refs[ref]["pid"]
            ):
                raise Problem("窗口未获得焦点或已被切换，为避免误操作已停止。请手动激活目标窗口。")

        check()
        action = args["action"]
        if action in ("click", "double_click", "right_click", "scroll"):
            x, y = args.get("x", -1), args.get("y", -1)
            if not 0 <= x < w or not 0 <= y < h:
                raise Problem("请指定窗口内的原始像素坐标 x 和 y。")
            point = (left + x, top + y)
            win32api.SetCursorPos(point)
            time.sleep(0.08)
            check()
            if gui.GetAncestor(gui.WindowFromPoint(point), 2) != hwnd:
                raise Problem("坐标被其他窗口覆盖。")
            if action == "scroll":
                win32api.mouse_event(wc.MOUSEEVENTF_WHEEL, 0, 0, 120 * args.get("steps", -3), 0)
            else:
                down, up = (8, 16) if action == "right_click" else (2, 4)
                for _ in range(2 if action == "double_click" else 1):
                    check()
                    win32api.mouse_event(down, 0, 0)
                    win32api.mouse_event(up, 0, 0)
        elif action == "type":
            if not args.get("text"):
                raise Problem("type 操作必须包含非空 text。")
            if not run_uia(_can_type):
                raise Problem("无法确认输入位置或目标是密码框，请亲自输入。")
            check()
            type_unicode(args.get("text", ""), check)
        elif action == "key":
            if args.get("key") not in SHORTCUTS:
                raise Problem("请选择可用的快捷键。")
            codes = [KEYS[k] for k in args["key"].split("+")]
            try:
                for k in codes:
                    win32api.keybd_event(k, 0, 0, 0)
            finally:
                for k in reversed(codes):
                    win32api.keybd_event(k, 0, 2, 0)
        return {"action": action, "sent": True, "hint": "请重新观察窗口验证结果。"}, None


def hotkey(on_stop, on_ready=lambda: None):
    """Run in a daemon thread. Ctrl+Alt+F8 remains available outside our window."""
    ident = 0x6A42
    if not user32.RegisterHotKey(None, ident, 1 | 2 | 0x4000, 0x77):
        return
    try:
        on_ready()
        msg = wt.MSG()
        while user32.GetMessageW(ct.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x312 and msg.wParam == ident:
                on_stop()
    finally:
        user32.UnregisterHotKey(None, ident)
