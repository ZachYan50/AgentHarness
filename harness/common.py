from __future__ import annotations

import json
import os
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
HOME = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "AgentHarness"
DEFAULT_WORKSPACE = Path.home() / "AgentHarness" / "Workspace"


class Problem(Exception):
    """A failure that can be shown to the user and, for tools, the model."""


def uid() -> str:
    return uuid.uuid4().hex


def now() -> int:
    return int(time.time() * 1000)


def encode(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def clean(text: str, secret: str = "") -> str:
    if secret:
        text = text.replace(secret, "[密钥已隐藏]")
    text = re.sub(r"(?i)(?<![a-zA-Z0-9_])(?:bsk_|sk-|AIza|gh[pousr]_)[a-zA-Z0-9_-]{14,}", "[密钥已隐藏]", text)
    return re.sub(r"(?i)(Bearer\s+|(?:api[-_]?key|password|token)\s*[:=]\s*)[^\s,;]{6,}", r"\1[已隐藏]", text)


def clip(text: str, limit: int = 12000) -> str:
    return text if len(text) <= limit else text[:limit] + f"\n…（已截断，共 {len(text)} 字符）"


def as_text(data):
    if b"\x00" in data:
        raise Problem("文件可能是二进制格式，仅支持文本和 Excel 工作簿。")
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeError:
            pass
    raise Problem("文本编码不受支持，请转换为 UTF-8。")


def seal(data: bytes, home: Path = HOME) -> bytes:
    import win32crypt

    return win32crypt.CryptProtectData(data, "AgentHarness", None, None, None, 1)


def unseal(data: bytes, home: Path = HOME) -> bytes:
    import win32crypt

    try:
        return win32crypt.CryptUnprotectData(bytes(data), None, None, None, 1)[1]
    except Exception as exc:
        raise Problem("当前 Windows 账户无法解密数据，请重新配置。") from exc


def rename_new(src: Path, dst: Path):
    """Atomically publish only if the destination does not already exist."""
    src.rename(dst)


def open_local(target: str):
    os.startfile(target)


def plain(value: Any, name: str, limit: int = 255, optional: bool = False) -> str:
    if (
        not isinstance(value, str)
        or len(value) > limit
        or "\0" in value
        or (not value.strip() and not optional)
    ):
        raise Problem(f"{name}格式不正确，最多 {limit} 字符。")
    return value.strip()
