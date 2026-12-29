"""User-selected skills, opt-in MCP over stdio, and approval-gated command execution."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import re
import subprocess
import yaml

from .command import command_result, reap_command
from .common import ROOT, Problem, clean, clip, plain


def skills(home: Path):
    items = []
    seen = set()
    for folder, builtin in ((ROOT / "skills", True), (home / "skills", False)):
        folder.mkdir(exist_ok=True, parents=True) if not builtin else None
        for path in sorted(folder.glob("*/SKILL.md")):
            try:
                if (
                    path.is_symlink()
                    or not path.resolve().is_relative_to(folder)
                    or path.stat().st_size > 48000
                ):
                    continue
                value = path.read_text("utf-8-sig")
                parts = value.split("---", 2)
                if len(parts) != 3 or parts[0].strip():
                    continue
                meta = yaml.safe_load(parts[1])
                ident = meta["name"]
                if not re.fullmatch(r"[a-z][a-z0-9-]{0,50}", ident) or ident in seen:
                    continue
                triggers = meta.get("triggers", [])
                if isinstance(triggers, str):
                    triggers = [x.strip() for x in triggers.split(",")]
                item = dict(
                    triggers=[
                        t.strip() for t in triggers[:20] if isinstance(t, str) and 1 < len(t.strip()) <= 48
                    ]
                    if isinstance(triggers, list)
                    else [],
                    id=ident,
                    name=plain(meta.get("title", ident), "技能名称", 48),
                    description=plain(meta["description"], "技能说明", 320),
                    prompt=plain(meta.get("prompt", ""), "起始提示", 600, True),
                    body=plain(parts[2], "技能内容", 16000),
                    builtin=builtin,
                )
                items.append(item)
                seen.add(ident)
            except (
                OSError,
                UnicodeError,
                TypeError,
                AttributeError,
                ValueError,
                KeyError,
                Problem,
                yaml.YAMLError,
            ):
                continue
    return items


def safe_env():
    return {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "APPDATA",
            "LOCALAPPDATA",
            "SYSTEMROOT",
            "WINDIR",
            "TEMP",
            "TMP",
            "PATH",
            "PATHEXT",
            "USERPROFILE",
            "USERNAME",
            "COMSPEC",
            "HOMEDRIVE",
            "HOMEPATH",
            "PROGRAMFILES",
            "PROGRAMFILES(X86)",
            "PROGRAMDATA",
            "NUMBER_OF_PROCESSORS",
            "PROCESSOR_ARCHITECTURE",
            "PUBLIC",
            "PSMODULEPATH",
        }
    }


async def shell(command: str, cwd: Path, timeout=60):  # noqa: ASYNC109
    import win32job
    import win32api

    root = Path(os.environ["SystemRoot"])
    exe = root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    prefix = "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false);$OutputEncoding=[Console]::OutputEncoding;$ErrorActionPreference='Stop';\n"
    job = win32job.CreateJobObject(None, "")
    limits = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
    limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, limits)
    proc = await asyncio.create_subprocess_exec(
        str(exe),
        "-NoLogo",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        prefix + command,
        cwd=cwd,
        env=safe_env(),
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdin=subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        handle = win32api.OpenProcess(0x101 | 0x400, False, proc.pid)
        try:
            win32job.AssignProcessToJobObject(job, handle)
        finally:
            handle.Close()
        return await command_result(proc, timeout, "PowerShell")
    finally:
        job.Close()
        await reap_command(proc)


def server_spec(data):
    name = plain(data.get("name", ""), "服务名", 32)
    if not re.fullmatch(r"[A-Za-z][a-zA-Z0-9_-]*", name):
        raise Problem("MCP 服务名需以字母开头，使用英文、数字、连字符、下划线。")
    exe = Path(plain(data.get("command", ""), "程序路径", 512).strip('"'))
    if (
        not exe.is_absolute()
        or str(exe).startswith("\\\\")
        or not exe.is_file()
        or (exe.suffix.lower() != ".exe")
    ):
        raise Problem("请指定本地可执行程序的完整 .exe 路径。")
    args = data.get("args")
    if (
        not isinstance(args, list)
        or len(args) > 48
        or any(not isinstance(x, str) or len(x) > 1024 or "\0" in x for x in args)
    ):
        raise Problem("命令参数应为字符串列表。")
    if any(clean(x) != x for x in args):
        raise Problem("请勿在启动参数中放入密钥。")
    return dict(name=name, command=str(exe), args=args)


async def mcp_request(server, tool=None, arguments=None):
    """No background subprocess. Even listing tools starts code, so the user must approve."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.types import TextContent

    params = StdioServerParameters(
        command=server["command"],
        args=server["args"],
        env={**safe_env(), "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
    )
    try:
        async with (
            asyncio.timeout(60),
            stdio_client(params) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            if tool is None:
                return [
                    dict(name=t.name, description=clip(t.description or "", 500), schema=t.input_schema)
                    for t in (await session.list_tools()).tools[:70]
                ]
            result = await session.call_tool(tool, arguments or {})
            return {
                "error": bool(result.is_error),
                "text": clip("\n".join(c.text for c in result.content if isinstance(c, TextContent))),
            }
    except Exception as e:
        raise Problem("MCP 服务启动失败、超时或工具调用失败，请检查程序和参数。") from e
