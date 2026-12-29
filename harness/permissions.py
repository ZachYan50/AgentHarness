"""Turn capabilities. A skill, prompt, prior turn or model can never grant a tool."""

from __future__ import annotations

from dataclasses import dataclass

from .catalog import CATALOG
from .common import Problem

MODES = ("chat", "read", "write")
LABELS = {"chat": "聊天", "read": "只读", "write": "工作区内修改"}
OBSERVE = {"list_windows", "inspect_window", "window_image"}
CONTROL = {"desktop_action", "control_action"}


def migrate(prefs):
    data = dict(prefs)
    if data.get("mode") in ("ask", "auto"):
        data["autoNew"] = data["mode"] == "auto"
        data["mode"] = "write"
    if data.get("mode") not in MODES:
        data["mode"] = "read"
    return data


@dataclass(frozen=True)
class Permissions:
    mode: str
    groups: frozenset
    scoped: bool = False
    system: bool = False
    vision: bool = False

    @classmethod
    def for_turn(cls, mode, prefs, scoped=False, system=False, vision=False):
        if mode not in MODES:
            raise Problem("未知的权限模式。")
        if system and mode != "write":
            raise Problem("聊天和只读模式不能临时授权系统操作。")
        if scoped and (mode == "chat" or "desktop" not in prefs["groups"]):
            raise Problem("请先切换到只读或工作区内修改并启用桌面工具。")
        groups = frozenset(prefs["groups"]) | ({"mcp"} if prefs.get("servers") else set())
        return cls(mode, groups, scoped, system is True, vision)

    @property
    def writable(self):
        return self.mode == "write"

    def allows(self, name):
        if self.mode == "chat" or name not in CATALOG:
            return False
        group = CATALOG[name][1]
        if self.scoped and name not in OBSERVE | CONTROL:
            return False
        if group == "read":
            return True
        if group == "write":
            return self.writable
        if group == "lookup":
            return "web" in self.groups
        if group == "web":
            return self.writable and "web" in self.groups
        if group in ("vision", "desktop"):
            if "desktop" not in self.groups or group == "vision" and not self.vision:
                return False
            return name in OBSERVE or self.writable and (self.scoped or self.system)
        if group in ("shell", "mcp"):
            return self.writable and self.system and group in self.groups
        return False

    def description(self):
        if self.mode == "chat":
            return "当前是「聊天」，只能依据你在对话中提供的内容作答。读取本机文件或搜索网页可切换到「只读」。"
        if self.scoped:
            return "本轮限定为你指定的一个窗口。" + (
                "每次操作都需确认。" if self.writable else "只能查看，不能点击或输入。"
            )
        desc = f"当前是「{LABELS[self.mode]}」，可以读取当前账户有权访问的本机文件，包括工作区以外的文件。"
        desc += "可以搜索公开网页、读取网址。" if "web" in self.groups else "网页工具已在设置中关闭。"
        desc += "文件工具只能修改当前工作区内的文件。" if self.writable else "不能修改文件或操作应用。"
        if self.system:
            desc += "本轮已临时启用系统工具，每次执行仍需你确认。"
        return desc
