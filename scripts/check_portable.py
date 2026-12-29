"""Run our Windows artifact with an empty model folder, no development PATH and a non-ASCII install path."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "release/AgentHarness-Windows-x64.zip"


def verify():
    with ARCHIVE.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    if digest != ARCHIVE.with_suffix(".zip.sha256").read_text("ascii").split()[0]:
        raise ValueError("Checksum mismatch")
    scratch = ROOT / ".test-run"
    scratch.mkdir(exist_ok=True)
    if scratch.resolve().parent != ROOT or scratch.is_junction() or scratch.is_symlink():
        raise ValueError("Test folder is not in the project")
    with tempfile.TemporaryDirectory(dir=scratch, prefix="便携包 验证 ") as temp:
        folder = Path(temp).resolve()
        if folder.parent != scratch:
            raise ValueError("Unexpected temporary folder")
        with zipfile.ZipFile(ARCHIVE) as bundle:
            for part in bundle.namelist():
                if not (folder / part).resolve().is_relative_to(folder):
                    raise ValueError("Unexpected path in ZIP")
            bundle.extractall(folder)
        app = folder / "AgentHarness/AgentHarness.exe"
        if list((app.parent / "models").glob("*")):
            raise ValueError("Expected an empty model folder")
        system = Path(os.environ["SystemRoot"])
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.upper().startswith(("PYTHON", "LLAMA_", "VIRTUAL_ENV", "CONDA", "OLLAMA", "HF_", "MCP_"))
        }
        env["PATH"] = os.pathsep.join((str(system / "System32"), str(system), str(system / "System32/Wbem")))
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        result = subprocess.run(
            [str(app), "--smoke", "--verify-tools"],
            cwd=folder,
            env=env,
            timeout=150,
            creationflags=subprocess.CREATE_NO_WINDOW,
            startupinfo=startup,
            stdin=subprocess.DEVNULL,
            check=False,
        )
        if result.returncode:
            raise SystemExit(f"Portable smoke test failed: {result.returncode}")
        if list((app.parent / "models").glob("*")):
            raise ValueError("Smoke test unexpectedly created a model")
        print(
            "PORTABLE PASS: WebView2, DPAPI, Excel, local reads, permission routing, web parser, PDF import, UIA, MCP imports and Edge in a clean run"
        )


if __name__ == "__main__":
    verify()
