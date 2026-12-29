"""Assemble a portable folder and a smaller distribution zip without any model weights."""

from __future__ import annotations
import argparse
import hashlib
import importlib.metadata
import json
import os
from contextlib import contextmanager
from pathlib import Path
import shutil
import sys
import tempfile
import zipfile

BASE = Path(__file__).resolve().parents[1]
STAGE = BASE / "build/stage/AgentHarness"
OUT = BASE / "release"
PORTABLE = OUT / "AgentHarness"
SMALL = OUT / "AgentHarness-Windows-x64.zip"
SOURCE = OUT / "AgentHarness-Source.zip"
GUIDES = (
    "快速开始.md",
    "GPU加速.md",
    "验证说明.md",
    "验证结果.json",
    "示例结果.png",
    "联网与权限.png",
    "调研报告.png",
    "模型商店.png",
)


def notices():
    notes = [
        "AgentHarness / Windows x64 — bundled open-source components\n",
        "The CPU and optional Vulkan inference backends use llama.cpp build b13724 (MIT).\n"
        + "The runtime's licenses are in _internal/runtime. Model weights have separate terms.\n"
        + "Windows system components, the WebView2 runtime and Edge/Chrome are not redistributed.\n",
    ]
    py_license = Path(sys.base_prefix) / "LICENSE.txt"
    if py_license.is_file():
        notes.extend(
            [
                "\n-- CPython " + sys.version.split()[0] + " --\n",
                py_license.read_text("utf-8", errors="replace"),
            ]
        )
    for dist in sorted(importlib.metadata.distributions(), key=lambda d: d.name.lower()):
        if dist.name.lower() in (
            "pip",
            "pyinstaller",
            "pyinstaller-hooks-contrib",
            "pytest",
            "pytest-asyncio",
            "ruff",
        ):
            continue
        license_id = dist.metadata.get("License-Expression") or dist.metadata.get("License") or ""
        notes.append(f"\n-- {dist.name} {dist.version} --\n{license_id}\n")
        for rel in dist.files or []:
            if ".dist-info/" in str(rel) and rel.name.lower().startswith(
                ("license", "copying", "notice", "authors")
            ):
                notes.append(Path(dist.locate_file(rel)).read_text("utf-8", errors="replace"))
    manifest = json.loads((BASE / "ui/package-lock.json").read_text("utf-8"))
    for folder, pkg in manifest["packages"].items():
        if not folder or pkg.get("dev"):
            continue
        notes.append(
            f"\n-- {folder.split('node_modules/')[-1]} {pkg['version']} --\n{pkg.get('license', '')}\n"
        )
        for file in (BASE / "ui" / folder).glob("*"):
            if file.is_file() and file.name.lower().startswith(("license", "notice", "copying")):
                notes.append(file.read_text("utf-8", errors="replace"))
    return "\n".join(notes)


def write_sha256(file):
    with file.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    file.with_name(file.name + ".sha256").write_text(digest + "  " + file.name + "\n", encoding="ascii")


@contextmanager
def _new_archive(target: Path, level: int):
    """An interrupted write must not leave a truncated release in place."""
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".pack-") as tmp:
        pending = Path(tmp) / target.name
        with zipfile.ZipFile(pending, "w", zipfile.ZIP_DEFLATED, compresslevel=level) as bundle:
            yield bundle
        write_sha256(pending)
        pending.replace(target)
        pending.with_suffix(".zip.sha256").replace(target.with_suffix(".zip.sha256"))


def source_archive():
    # The lightweight working tree omits the tests. Preserve the existing full source ZIP.
    required = (
        "tests/test_agent.py",
        "scripts/benchmark.py",
        "scripts/evaluate.py",
        "scripts/verify_release.py",
    )
    if not all((BASE / name).is_file() for name in required):
        print("当前目录缺少完整测试与评估脚本，跳过源码包，保留现有文件。请使用完整源码目录构建源码包。")
        return

    # Explicit source manifest. No user settings, caches, temporary reports, dependencies, or weights.
    patterns = [
        ".gitignore",
        "README.md",
        "LICENSE",
        ".gitattributes",
        "docs/preview-*.png",
        "AgentHarness.spec",
        "app.py",
        "pyproject.toml",
        "requirements.lock",
        "harness/*.py",
        "scripts/*.py",
        "scripts/*.ps1",
        "scripts/windows-version.txt",
        "docs/A-Star/AgentHarness.ico",
        "docs/A-Star/AgentHarness.svg",
        "skills/*/SKILL.md",
        "tests/*.py",
        "ui/src/*.tsx",
        "ui/src/*.ts",
        "ui/src/*.css",
        "ui/index.html",
        "ui/tsconfig.json",
        "ui/package.json",
        "ui/package-lock.json",
        "ui/vite.config.ts",
        *("docs/" + x for x in GUIDES),
    ]
    with _new_archive(SOURCE, 6) as bundle:
        for pattern in patterns:
            for path in sorted(BASE.glob(pattern)):
                if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(BASE):
                    bundle.write(path, Path("AgentHarness") / path.relative_to(BASE))
    print(SOURCE, SOURCE.stat().st_size)


def package(with_models):
    if not (STAGE / "AgentHarness.exe").exists():
        raise SystemExit("Build with PyInstaller first.")
    OUT.mkdir(exist_ok=True)
    PORTABLE.mkdir(exist_ok=True)
    # Only distribute known build artifacts; never ingest workspace or model paths from user settings.
    shutil.copytree(STAGE, PORTABLE, dirs_exist_ok=True)
    (PORTABLE / "THIRD_PARTY_NOTICES.txt").write_text(notices(), encoding="utf-8-sig")
    shutil.copy2(BASE / "LICENSE", PORTABLE / "LICENSE")
    for name in GUIDES:
        if (BASE / "docs" / name).exists():
            shutil.copy2(BASE / "docs" / name, PORTABLE / name)
    with _new_archive(SMALL, 5) as bundle:
        for path in sorted(STAGE.rglob("*")):
            if path.is_file():
                bundle.write(path, Path("AgentHarness") / path.relative_to(STAGE))
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.txt", *GUIDES):
            if (PORTABLE / name).exists():
                bundle.write(PORTABLE / name, Path("AgentHarness") / name)
        bundle.writestr("AgentHarness/models/", "")
    source_archive()
    folder = PORTABLE / "models"
    folder.mkdir(exist_ok=True)
    if with_models:
        for f in (BASE / "models").iterdir():
            if f.suffix not in (".txt", ".gguf", ".md"):
                continue
            dest = folder / f.name
            if not dest.exists() or f.suffix != ".gguf":
                if f.suffix == ".gguf":
                    try:
                        os.link(f, dest)
                        continue
                    except OSError:
                        pass
                shutil.copy2(f, dest)
    print(PORTABLE / "AgentHarness.exe")
    print(SMALL, SMALL.stat().st_size)


if __name__ == "__main__":
    arg = argparse.ArgumentParser()
    opt = arg.add_mutually_exclusive_group()
    opt.add_argument("--include-models", action="store_true")
    opt.add_argument("--no-models", action="store_true")
    package(arg.parse_args().include_models)
