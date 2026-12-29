"""Verify a distributable folder and both ZIPs without opening anything from the user's workspaces."""

from pathlib import Path
import zipfile
import hashlib
import re
import argparse
import json

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "release"
PORT = OUT / "AgentHarness"
FORBIDDEN = {".db", ".db-wal", ".db-shm", ".log", ".env", ".dpapi", ".secret", ".gguf", ".tmp", ".pyc"}
KEY = re.compile(rb"\b(?:sk-|bsk_(?:live|test)_v\d+_|hf_)[A-Za-z0-9_-]{25,}")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check_zip(source=False):
    name = "AgentHarness-Source.zip" if source else "AgentHarness-Windows-x64.zip"
    path = OUT / name
    actual = digest(path)
    assert actual == (OUT / (name + ".sha256")).read_text("ascii").split()[0]
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        assert len(set(names)) == len(names)
        assert z.testzip() is None
        if source:
            ui_version = json.loads(z.read("AgentHarness/ui/package.json"))["version"]
            assert json.loads(z.read("AgentHarness/ui/package-lock.json"))["version"] == ui_version
            assert f'__version__ = "{ui_version}"'.encode() in z.read("AgentHarness/harness/__init__.py")
            assert f"'FileVersion', '{ui_version}'".encode() in z.read(
                "AgentHarness/scripts/windows-version.txt"
            )
            required = [
                "docs/A-Star/AgentHarness.ico",
                "docs/A-Star/AgentHarness.svg",
                "ui/src/main.tsx",
                "ui/src/Market.tsx",
                "ui/src/Timeline.tsx",
                "harness/command.py",
                "harness/criteria.py",
                "harness/uia_worker.py",
                "docs/preview-light.png",
                "docs/preview-dark.png",
                "harness/sheets.py",
                "harness/transfer.py",
                "scripts/benchmark.py",
                "scripts/evaluate.py",
                "scripts/verify_release.py",
                "tests/test_package.py",
                "tests/test_timeline.py",
                "tests/test_runtime_regressions.py",
                "ui/src/market.css",
                "harness/market.py",
                "harness/acceleration.py",
                "tests/test_acceleration.py",
                "docs/GPU加速.md",
                "tests/test_market.py",
                "app.py",
                "scripts/build.ps1",
                "scripts/windows-version.txt",
                "harness/inference.py",
                "harness/facts.py",
                "harness/reading.py",
                "harness/websearch.py",
                "harness/permissions.py",
                "harness/selection.py",
                "tests/test_lookup.py",
                "tests/test_permissions.py",
                "docs/快速开始.md",
                "docs/示例结果.png",
                "docs/联网与权限.png",
                "docs/调研报告.png",
                "docs/模型商店.png",
                "docs/验证结果.json",
                "requirements.lock",
                "ui/package-lock.json",
            ]
        else:
            required = [
                "AgentHarness.exe",
                "_internal/agent.ico",
                "_internal/runtime/llama-server.exe",
                "_internal/runtime/vulkan/ggml-vulkan.dll",
                "GPU加速.md",
                "_internal/runtime/LICENSE-llama.cpp",
                "_internal/ui/dist/app.js",
                "_internal/skills/files/SKILL.md",
                "_internal/skills/translate/SKILL.md",
                "_internal/skills/writing/SKILL.md",
                "models/",
                "快速开始.md",
                "验证结果.json",
                "示例结果.png",
                "联网与权限.png",
                "调研报告.png",
                "模型商店.png",
                "THIRD_PARTY_NOTICES.txt",
            ]
        assert z.read("AgentHarness/LICENSE") == (ROOT / "LICENSE").read_bytes()
        icon = (ROOT / "docs/A-Star/AgentHarness.ico").read_bytes()
        assert (
            z.read("AgentHarness/" + ("docs/A-Star/AgentHarness.ico" if source else "_internal/agent.ico"))
            == icon
        )
        for file in required:
            assert "AgentHarness/" + file in names, file
        prefix = "AgentHarness/docs/" if source else "AgentHarness/"
        for filename in (
            "快速开始.md",
            "GPU加速.md",
            "验证说明.md",
            "验证结果.json",
            "示例结果.png",
            "联网与权限.png",
            "调研报告.png",
            "模型商店.png",
        ):
            expected = (ROOT / "docs" / filename).read_bytes()
            assert z.read(prefix + filename) == expected == (PORT / filename).read_bytes()
        guides = sorted((ROOT / "skills").glob("*/SKILL.md"))
        assert len(guides) == 9, "Refresh the built-in skill manifest."
        for f in guides:
            rel = f.relative_to(ROOT).as_posix()
            internal = PORT / "_internal" / rel
            archive = "AgentHarness/" + ("" if source else "_internal/") + rel
            assert z.read(archive) == internal.read_bytes() == f.read_bytes(), rel
        if not source:
            assert "AgentHarness/_internal/runtime/ggml-vulkan.dll" not in names
            module = "_internal/runtime/vulkan/ggml-vulkan.dll"
            assert (
                hashlib.sha256(z.read("AgentHarness/" + module)).hexdigest()
                == digest(PORT / module)
                == "c2bfb201ea1cd39befee1fb2bc4dd292626e38cf19b02e62c95f1c34d4df60fa"
            )
            for leaf in ("app.js", "style.css", "index.html"):
                rel = "ui/dist/" + leaf
                assert (
                    z.read("AgentHarness/_internal/" + rel)
                    == (PORT / "_internal" / rel).read_bytes()
                    == (ROOT / rel).read_bytes()
                ), leaf
        for member in names:
            p = Path(member)
            assert not p.is_absolute() and ".." not in p.parts and p.parts[0] == "AgentHarness"
            assert p.suffix.casefold() not in FORBIDDEN, member
            assert p.suffix.casefold() not in {".deb", ".so", ".sh", ".dylib", ".safetensors"}, member
            assert "playwright/driver/package/bin/" not in member, member
            assert not {".test-run", ".git", "__pycache__", ".venv", "node_modules"}.intersection(p.parts), (
                member
            )
            if p.suffix.casefold() in (
                ".py",
                ".ts",
                ".tsx",
                ".md",
                ".json",
                ".ps1",
                ".txt",
                ".css",
                ".js",
                ".cjs",
                ".sh",
                ".lock",
                ".toml",
                ".spec",
                ".html",
            ):
                data = z.read(member)
                assert not KEY.search(data), member
                if source or not member.startswith("AgentHarness/_internal/"):
                    assert not re.search(rb"(?i)C:[\\/]+Users[\\/]+\d+[\\/]", data), member
            if not source and not member.endswith("/"):
                local = OUT / p
                assert local.stat().st_size == z.getinfo(member).file_size
                with z.open(member) as content:
                    assert hashlib.file_digest(content, "sha256").hexdigest() == digest(local), member
    print("OK", name, len(names), "entries", path.stat().st_size, "bytes", actual)


def check_models():
    source = (PORT / "models/来源.md").read_text("utf-8")
    known = re.findall(r"^([a-f0-9]{64})  (\S+\.gguf)$", source, re.MULTILINE)
    assert len(known) == 2
    for sha, name in known:
        path = PORT / "models" / name
        assert digest(path) == sha, name
        print("OK", name, path.stat().st_size, "bytes")


if __name__ == "__main__":
    opts = argparse.ArgumentParser()
    opts.add_argument("--include-models", action="store_true")
    opts.add_argument("--offline", action="store_true", help="Check the complete 23-case offline run.")
    args = opts.parse_args()
    check_zip()
    check_zip(True)
    results = json.loads((PORT / "验证结果.json").read_text("utf-8"))
    assert results["version"] == json.loads((ROOT / "ui/package.json").read_text("utf-8"))["version"]
    from report import CASES

    expected = [k for k in CASES if not args.offline or k != "liveweb"]
    assert results["suite"] == ("offline" if args.offline else "live")
    assert len(results["models"]) == 2 and all(
        m["passed"] == m["total"] == len(expected) for m in results["models"]
    )
    for m in results["models"]:
        assert [r["case"] for r in m["runs"]] == expected
        rows = {r["case"]: r for r in m["runs"]}
        assert all(r["passed"] for r in rows.values())
        if not args.offline:
            assert rows["liveweb"]["mode"] == "read"
            assert rows["liveweb"]["guides"] == ["research"]
            assert rows["liveweb"]["tools"] == ["web_search"] and rows["liveweb"]["source_count"] > 0
        assert set(rows["cross"]["guides"]) == {"files", "report"}
        assert rows["cross"]["tools"][0] == "read_text" and "write_text" in rows["cross"]["tools"]
        assert rows["semantic"]["guides"] == ["brand"] and rows["semantic"]["generations"] >= 1
        assert rows["translation"]["guides"] == ["translate"]
        assert rows["desktop"]["tools"] == ["list_windows"]
        assert rows["chat"]["tools"] == [] and rows["translation"]["tools"] == []
    if args.include_models:
        check_models()
