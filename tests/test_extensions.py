import asyncio
import sys
from pathlib import Path
import pytest
from harness.browser import Browser, public_address
from harness.extensions import mcp_request, safe_env, shell, server_spec, skills
from harness.common import Problem


@pytest.mark.asyncio
async def test_mcp():
    server = server_spec(
        dict(
            name="fixture",
            command=sys.executable,
            args=[str(Path(__file__).with_name("fixture_mcp.py").resolve())],
        )
    )
    names = await mcp_request(server)
    assert names[0]["name"] == "echo"
    assert (await mcp_request(server, "echo", {"msg": "校验成功"}))["text"] == "校验成功"


def test_sanitized_env(monkeypatch):
    monkeypatch.setenv("TEST_SECRET", "sample")
    assert "TEST_SECRET" not in safe_env()
    with pytest.raises(Problem):
        server_spec(dict(name="test", command="relative.exe", args=[]))


def test_skills(tmp_path):
    folder = tmp_path / "skills" / "review"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("---\nname: review\ndescription: check\n---\nhello", encoding="utf8")
    assert {s["id"] for s in skills(tmp_path)} == {
        "code",
        "data",
        "research",
        "files",
        "writing",
        "translate",
        "organize",
        "desktop",
        "report",
        "review",
    }


@pytest.mark.asyncio
async def test_shell_timeout_and_unicode(tmp_path):
    result = await shell("Write-Output '测试完成'", tmp_path)
    assert result["exitCode"] == 0 and result["text"].strip() == "测试完成"
    with pytest.raises(Problem):
        await shell("Start-Sleep -Seconds 12", tmp_path, timeout=1)


@pytest.mark.asyncio
async def test_url_filter():
    for url in [
        "http://127.0.0.1/",
        "http://[::1]/",
        "file:///C:/",
        "http://localhost",
        "http://user@example.org",
        "http://192.168.3.4",
        "javascript:alert(1)",
    ]:
        assert not await public_address(url)


@pytest.mark.asyncio
async def test_browser():
    b = Browser(headless=True)
    try:
        await b.start()
        await b.page.set_content("""<label>姓名<input id="who"></label><button onclick="document.title=document.getElementById('who').value">保存</button>
                                 <input type="password" id="hidden">""")
        snap = await b.snapshot()
        assert snap["controls"][0]["label"] == "姓名"
        await b.run("browser_action", dict(action="fill", id=1, text="验证"))
        data = await b.run("browser_action", dict(action="click", id=2))
        assert data["title"] == "验证"
        with pytest.raises(Problem):
            await b.run("browser_action", dict(action="fill", id=3, text="blocked"))
        with pytest.raises(Problem):
            await b.run("browser_open", dict(url="file:///example"))
    finally:
        await b.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("char,size", [("x", 24000), ("x", 24576), ("测", 20000), ("测", 110000)])
async def test_shell_unicode_and_truncation(tmp_path, char, size):
    command = f"[Console]::Write(('{char}'*{size}))"
    result = await shell(command, tmp_path, timeout=12)
    assert result["exitCode"] == 0
    assert result["truncated"] is (size > 24000)
    assert result["text"].splitlines()[0] == char * min(size, 24000)
    assert "\ufffd" not in result["text"]


@pytest.mark.asyncio
async def test_shell_cancel_with_full_pipe(tmp_path):
    marker = tmp_path / "started"
    command = (
        "$s = 'x'*65536; Set-Content -LiteralPath started -Value ok; while ($true) { [Console]::Write($s) }"
    )
    task = asyncio.create_task(shell(command, tmp_path, timeout=15))
    try:
        async with asyncio.timeout(10):
            while not marker.exists() and not task.done():
                await asyncio.wait({task}, timeout=0.02)
        assert marker.is_file() and not task.done()
        await asyncio.sleep(0.1)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=5)
