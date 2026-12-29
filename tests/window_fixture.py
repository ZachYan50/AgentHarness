"""A private Win32 window for UI Automation tests. No input focus requested."""

import json
import os
import uuid
import win32api
import win32con as wc
import win32gui as gui


def window_proc(hwnd, msg, w, param):
    if msg == wc.WM_COMMAND and win32api.LOWORD(w) == 102:
        gui.SetWindowText(gui.GetDlgItem(hwnd, 101), "confirmed")
        return 0
    if msg == wc.WM_DESTROY:
        gui.PostQuitMessage(0)
        return 0
    return gui.DefWindowProc(hwnd, msg, w, param)


name = "AH-" + uuid.uuid4().hex
mod = win32api.GetModuleHandle(None)
cl = gui.WNDCLASS()
cl.lpszClassName = name
cl.lpfnWndProc = window_proc
cl.hInstance = mod
gui.RegisterClass(cl)
hwnd = gui.CreateWindowEx(
    wc.WS_EX_TOOLWINDOW | wc.WS_EX_NOACTIVATE | wc.WS_EX_LAYERED,
    name,
    name,
    wc.WS_OVERLAPPEDWINDOW,
    40,
    40,
    300,
    140,
    0,
    0,
    mod,
    None,
)
gui.SetLayeredWindowAttributes(hwnd, 0, 5, wc.LWA_ALPHA)
gui.CreateWindowEx(
    0, "EDIT", "", wc.WS_CHILD | wc.WS_VISIBLE | wc.WS_BORDER, 6, 8, 240, 26, hwnd, 101, mod, None
)
gui.CreateWindowEx(
    0,
    "BUTTON",
    "AH verify",
    wc.WS_CHILD | wc.WS_VISIBLE | wc.BS_PUSHBUTTON,
    6,
    42,
    120,
    28,
    hwnd,
    102,
    mod,
    None,
)
gui.ShowWindow(hwnd, wc.SW_SHOWNOACTIVATE)
gui.UpdateWindow(hwnd)
print(json.dumps(dict(window=str(hwnd), title=name, pid=os.getpid())), flush=True)
gui.PumpMessages()
