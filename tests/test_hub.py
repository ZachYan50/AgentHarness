"""Offline HF protocol fixtures. No network, weights, or downloaded code."""

import hashlib
import struct

import httpx
import pytest

from harness import hub
from harness.common import Problem
from harness.models import inspect_model


def tiny_gguf(label="0.1B", name="Tiny"):
    def string(value):
        data = value.encode()
        return struct.pack("<Q", len(data)) + data

    metas = {"general.name": name, "general.architecture": "llama", "general.size_label": label}
    meta = b"".join(string(k) + struct.pack("<I", 8) + string(v) for k, v in metas.items())
    tensor = string("layer") + struct.pack("<IQIQ", 1, 256, 0, 0)
    return struct.pack("<4sIQQ", b"GGUF", 3, 1, len(metas)) + meta + tensor + bytes(1400)


def mock_hub(monkeypatch, folder, payload, body=None):
    repo = "example/tiny-instruct-GGUF"
    full = payload if body is None else body
    part = hashlib.sha256(full).hexdigest()
    rev = "c" * 40
    names = [
        "tiny-Q4_K_M.gguf",
        "tiny-7B.gguf",
        "mmproj.gguf",
        "tiny-00001-of-00002.gguf",
        "../../unwanted.gguf",
    ]
    progress = []

    def handler(request):
        assert not request.headers.get("authorization")
        assert request.url.host == "huggingface.co" and request.method == "GET"
        if request.url.path == "/api/models/" + repo:
            return httpx.Response(
                200,
                json={
                    "sha": rev,
                    "siblings": [
                        {"rfilename": name, "size": len(full), "lfs": {"sha256": part}} for name in names
                    ],
                },
            )
        assert request.url.path == f"/{repo}/resolve/{rev}/tiny-Q4_K_M.gguf"
        offset = 0
        if request.headers.get("range"):
            offset = int(request.headers["range"].removeprefix("bytes=").removesuffix("-"))
        progress.append(offset)
        headers = {"content-range": f"bytes {offset}-{len(payload) - 1}/{len(payload)}"} if offset else {}
        return httpx.Response(206 if offset else 200, headers=headers, content=payload[offset:])

    monkeypatch.setattr(hub, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return hub.Hub(folder), repo, progress, folder / (".partial-" + part + ".gguf.tmp")


@pytest.mark.asyncio
@pytest.mark.parametrize("offset", [0, 57, 500])
async def test_resume_and_import(tmp_path, monkeypatch, offset):
    payload = tiny_gguf()
    h, repo, ranges, stage = mock_hub(monkeypatch, tmp_path, payload)
    files = await h.find("https://huggingface.co/" + repo + "/tree/main")
    assert len(files) == 1 and files[0]["name"] == "tiny-Q4_K_M.gguf"
    if offset:
        stage.write_bytes(payload[:offset])
    path = await h.download(files[0]["id"])
    assert ranges == [offset] and h.progress is None
    assert path.read_bytes() == payload and inspect_model(path)["params"] == 256
    assert not stage.exists()
    with pytest.raises(Problem, match="同名"):
        await h.download(files[0]["id"])


@pytest.mark.asyncio
async def test_invalid_checksum_does_not_register(tmp_path, monkeypatch):
    h, repo, _, stage = mock_hub(monkeypatch, tmp_path, tiny_gguf()[:-1] + b"1", tiny_gguf())
    files = await h.find(repo)
    with pytest.raises(Problem, match="SHA-256"):
        await h.download(files[0]["id"])
    assert not list(tmp_path.glob("*.gguf")) and not stage.exists()


@pytest.mark.asyncio
async def test_metadata_limit_holds_before_registration(tmp_path, monkeypatch):
    h, repo, _, stage = mock_hub(monkeypatch, tmp_path, tiny_gguf("7B"))
    files = await h.find(repo)
    with pytest.raises(Problem, match="4B"):
        await h.download(files[0]["id"])
    assert not list(tmp_path.glob("*.gguf")) and not stage.exists()


@pytest.mark.asyncio
async def test_redirect_requires_trusted_https():
    req = httpx.Request("GET", "https://huggingface.co/a/b")
    for url in (
        "https://huggingface.co.attacker.invalid/path",
        "http://cdn.huggingface.co/a",
        "https://example.org",
    ):
        with pytest.raises(Problem):
            await hub.safe_redirect(httpx.Response(302, headers={"location": url}, request=req))
    await hub.safe_redirect(
        httpx.Response(302, headers={"location": "https://cdn-lfs.hf.co/path"}, request=req)
    )


@pytest.mark.parametrize(("label", "name"), [("5000M", "small"), ("", "Small-8B-Instruct"), ("7B", "model")])
def test_reject_oversized_branding(tmp_path, label, name):
    path = tmp_path / "tiny.gguf"
    path.write_bytes(tiny_gguf(label, name))
    with pytest.raises(Problem, match="4B"):
        inspect_model(path)


def deletion(item, **overrides):
    return dict({"id": item["id"], "revision": item["revision"], "confirmed": True}, **overrides)


@pytest.mark.asyncio
async def test_delete_imported_and_last_model(tmp_path, monkeypatch):
    from harness.service import Service

    folder = tmp_path / "models"
    folder.mkdir()
    first = folder / "one.gguf"
    first.write_bytes(tiny_gguf())
    other = tmp_path / "external.gguf"
    other.write_bytes(tiny_gguf(name="External"))
    mm = tmp_path / "mmproj.gguf"
    mm.write_bytes(b"keep")
    app = Service(tmp_path / "data", folder, tmp_path / "work")
    try:
        app.library.add(str(other))
        chosen = app.library.selected
        assert chosen["external"]
        app.db.put("mm:" + chosen["id"], str(mm))
        app.engine.loaded = chosen["id"]
        original = app.engine.close

        async def close():
            assert other.is_file()
            await original()

        with monkeypatch.context() as ctx:
            ctx.setattr(app.engine, "close", close)
            state = await app.api("deleteModel", deletion(chosen))
        assert not app.engine.loaded and not other.exists() and mm.read_bytes() == b"keep"
        assert not app.db.get("files") and not app.db.get("mm:" + chosen["id"])
        assert len(state["models"]) == 1 and app.library.selected["path"] == str(first)
        state = await app.api("deleteModel", deletion(app.library.selected))
        assert not state["models"] and not state["selected"] and not first.exists()
        first.write_bytes(tiny_gguf())
        assert len((await app.api("scan", {}))["models"]) == 1
    finally:
        await app.close()


@pytest.mark.asyncio
async def test_reject_stale_and_unconfirmed_delete(tmp_path):
    from harness.service import Service

    model = tmp_path / "test.gguf"
    model.write_bytes(tiny_gguf())
    app = Service(tmp_path / "data", tmp_path, tmp_path / "work")
    try:
        item = app.library.selected
        for invalid in (
            {"id": "unknown"},
            {"confirmed": False},
            {"revision": "old"},
            {"projectLink": str(model)},
        ):
            with pytest.raises(Problem):
                await app.api("deleteModel", deletion(item, **invalid))
            assert model.exists()
        model.write_bytes(tiny_gguf(name="Replaced model"))
        with pytest.raises(Problem, match="已变化"):
            await app.api("deleteModel", deletion(item))
        assert model.exists()
    finally:
        await app.close()


@pytest.mark.parametrize("include", [False, True])
def test_delete_project_pair(tmp_path, include):
    from harness.models import Library
    from harness.store import Store

    folder = tmp_path / "release" / "AgentHarness" / "models"
    folder.mkdir(parents=True)
    (tmp_path / "AgentHarness.spec").touch()
    alias = tmp_path / "models" / "tiny.gguf"
    alias.parent.mkdir()
    alias.write_bytes(tiny_gguf())
    model = folder / alias.name
    model.hardlink_to(alias)
    store = Store(tmp_path / "data")
    try:
        lib = Library(store, folder)
        assert lib.selected["links"] == 2 and lib.selected["projectLink"] == str(alias)
        lib.delete(deletion(lib.selected, projectLink=str(alias) if include else None))
        assert alias.exists() != include and not model.exists() and not lib.items
    finally:
        store.close()


def test_failed_delete_does_not_hide_model(tmp_path, monkeypatch):
    from harness.models import Library
    from harness.store import Store

    model = tmp_path / "busy.gguf"
    model.write_bytes(tiny_gguf())
    store = Store(tmp_path / "data")
    try:
        lib = Library(store, tmp_path)

        def busy(path):
            raise PermissionError("locked")

        with monkeypatch.context() as ctx:
            ctx.setattr(type(model), "unlink", busy)
            with pytest.raises(Problem, match="占用"):
                lib.delete(deletion(lib.selected))
        lib.scan()
        assert lib.selected and model.exists()
    finally:
        store.close()
