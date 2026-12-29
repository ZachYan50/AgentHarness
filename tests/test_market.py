"""Offline public Hub adapter and service regression tests."""

import struct
import hashlib

import pytest
import httpx

from harness import hub
from harness.common import Problem
from harness.inference import Prediction
from harness.market import Market, info, paragraphs, parse_search
from harness.models import inspect_model
from harness.service import Service
from harness.store import Store


def gguf(label="1B"):
    def string(text):
        body = text.encode()
        return struct.pack("<Q", len(body)) + body

    kv = {"general.name": "Test", "general.architecture": "llama", "general.size_label": label}
    header = b"".join(string(k) + struct.pack("<I", 8) + string(v) for k, v in kv.items())
    return (
        struct.pack("<4sIQQ", b"GGUF", 3, 1, len(kv))
        + header
        + string("weights")
        + struct.pack("<IQIQ", 1, 512, 0, 0)
        + bytes(1500)
    )


def row(name="test/demo-2B-Instruct-GGUF", **kw):
    body = gguf()
    r = dict(
        id=name,
        sha="f" * 40,
        tags=["zh", "license:apache-2.0", "conversational", "gguf", "base_model:vendor/test"],
        gguf={"total": 2_000_000_000, "context_length": 8192},
        downloads=23878,
        likes=91,
        siblings=[
            dict(
                rfilename=f"files/demo-{q}.gguf",
                size=len(body),
                lfs={"sha256": hashlib.sha256(body).hexdigest()},
            )
            for q in ("Q2_K", "Q4_K_M", "Q8_0")
        ],
    )
    return {**r, **kw}


def test_default_is_unfiltered():
    params = parse_search({})
    assert set(params) == {"sort", "expand", "limit"}
    assert params["sort"] == "trendingScore"
    assert "gguf" in params["expand"]
    assert parse_search({"q": "千问3 4B"})["search"] == "Qwen3 4B"
    assert parse_search({"q": "Deep Seek"})["search"] == "DeepSeek"
    assert parse_search({"q": "中文编程助手模型"})["search"] == "Coder"
    assert parse_search({"q": "中文编程助手模型"})["filter"] == ["zh"]
    assert parse_search({"q": "语音转文字"})["pipeline_tag"] == "automatic-speech-recognition"
    filters = parse_search({"base": "vendor/Model", "sort": "downloads"})
    assert filters["filter"] == ["base_model:quantized:vendor/Model", "gguf"]


@pytest.mark.parametrize(
    "data",
    [
        {"q": r"D:\folder\item"},
        {"q": "https://other.invalid"},
        {"q": "hf_" + "x" * 21},
        {"base": "me/../bad"},
        {"size": "10000000"},
        {"author": "s/../x"},
        {"sort": "fee"},
        {"format": "unknown"},
        {"task": "bad"},
    ],
)
def test_bad_filters(data):
    with pytest.raises(Problem):
        parse_search(data)


@pytest.mark.asyncio
async def test_live_index_scope_pagination_cache_and_favorites(tmp_path, monkeypatch):
    log = []

    def handler(req):
        assert req.url.host == "huggingface.co"
        assert "authorization" not in req.headers
        log.append(dict(req.url.params))
        if req.url.params.get("cursor"):
            assert req.url.params["cursor"] == "more"
            return httpx.Response(
                200, json=[row("another/item", pipeline_tag="text-to-image", gguf=None, tags=[])]
            )
        assert "filter" not in req.url.params
        return httpx.Response(
            200,
            json=[
                row("one/big-120B"),
                row("two/restricted", gated="auto"),
                row("one/private", private=True),
                None,
            ],
            headers={"link": '<https://example.invalid/api?cursor=more>; rel="next"'},
        )

    monkeypatch.setattr(hub, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    store = Store(tmp_path / "db")
    try:
        market = Market(hub.Hub(tmp_path), store)
        first = await market.browse({})
        assert [s["repo"] for s in first["items"]] == ["one/big-120B", "two/restricted"]
        assert first["items"][0]["size"] == "120B" and first["items"][1]["access"]
        market.favorite({"repo": "one/big-120B", "save": True})
        assert Market(market.hub, store).favorite({})[0]["repo"] == "one/big-120B"
        assert market.favorite({"repo": "one/big-120B", "save": False}) == []
        assert (await market.browse({})) == first and len(log) == 1
        second = await market.browse({"next": first["next"]})
        assert not second["next"] and second["items"][0]["category"] == "文生图"
        assert len(log) == 2
        with pytest.raises(Problem):
            await market.browse({"next": "unknown"})
        await market.browse({"refresh": True})
        assert len(log) == 3
    finally:
        store.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 404, 429, 503])
async def test_hub_errors_do_not_change_provider(tmp_path, monkeypatch, status):
    def fail(req):
        return httpx.Response(status, content=b"untrusted")

    monkeypatch.setattr(hub, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(fail)))
    with pytest.raises(Problem) as exc:
        await Market(hub.Hub(tmp_path), None).browse({})
    assert "untrusted" not in str(exc.value)


def test_card_is_text_only():
    text = (
        "---\nlicense: test\n---\n# Demo\n<script>bad()</script>\n[Label](https://example.com)\n"
        + chr(96) * 3
        + "sh\necho hi\n"
        + chr(96) * 3
        + "\n"
        + "word.\n" * 330
    )
    parts, more = paragraphs(text)
    assert len(parts) > 1 and not more
    assert parts[0].startswith("Demo") and "Label" in parts[0]
    assert all(t not in "".join(parts) for t in ("license:", "echo hi", "bad()", "https://"))
    assert max(map(len, parts)) <= 900
    item = info(row())
    assert item["langs"] == ["中文"] and item["base"] == "vendor/test" and item["license"] == "apache-2.0"


@pytest.mark.asyncio
async def test_detail_variants_and_download_service(tmp_path, monkeypatch):
    def handler(req):
        if req.url.path.startswith("/api/models/"):
            return httpx.Response(200, json=row())
        assert req.url.path.endswith("/files/demo-Q4_K_M.gguf")
        return httpx.Response(200, content=gguf())

    monkeypatch.setattr(hub, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    app = Service(tmp_path / "db", tmp_path / "models", tmp_path / "workspace")
    try:
        info = await app.api("shopDetail", {"repo": "test/demo-2B-Instruct-GGUF"})
        assert not info["blocked"] and not info["canFind"]
        best = info["variants"][0]
        assert best["quant"] == "Q4_K_M"
        state = await app.api("download", {"id": best["id"]})
        assert state["models"][0]["id"] == state["selected"]
        assert (app.hub.folder / best["name"]).read_bytes() == gguf()
        assert await app.api("shopTransfers", {}) == []
        assert (await app.api("shopDetail", {"repo": "test/demo-2B-Instruct-GGUF"}))["variants"][0]["exists"]
        with pytest.raises(Problem):
            await app.api("download", {"id": "../not-a-token"})
    finally:
        await app.close()


@pytest.mark.asyncio
async def test_limits_affect_import_and_transfer_not_browsing(tmp_path):
    repo = "test/Model-8B-GGUF"
    app = Service(tmp_path / "data", tmp_path / "models", tmp_path / "work")

    async def public(*a, **kw):
        return row(repo, gguf={"total": 8_000_000_000}), ""

    app.market.request = public
    try:
        app.hub.folder.mkdir(exist_ok=True)
        model = app.hub.folder / "demo-8B.gguf"
        model.write_bytes(gguf("8B"))
        with pytest.raises(Problem):
            inspect_model(model)
        assert inspect_model(model, limit=8)["label"] == "8B"
        assert inspect_model(model, limit=0)["label"] == "8B"
        detail = await app.api("shopDetail", {"repo": repo})
        assert "4B" in detail["blocked"] and detail["item"]["size"] == "8B" and not app.hub.entries
        await app.api("prefs", {"modelLimit": 8})
        detail = await app.api("shopDetail", {"repo": repo})
        assert not detail["blocked"] and app.library.selected
        token = detail["variants"][0]["id"]
        await app.api("prefs", {"modelLimit": 4})
        assert not app.library.selected and model.exists() and not app.hub.entries
        with pytest.raises(Problem):
            await app.api("download", {"id": token})
        with pytest.raises(Problem):
            await app.api("prefs", {"modelLimit": False})
    finally:
        await app.close()


@pytest.mark.asyncio
async def test_missing_or_gated_or_other_task(tmp_path):
    market = Market(hub.Hub(tmp_path), None)

    async def public(url, *a, **kw):
        if url.endswith("Gated"):
            return row("test/Gated", gated="manual"), ""
        if url.endswith("Bert"):
            return row("test/Bert", pipeline_tag="fill-mask"), ""
        return row("test/Plain", siblings=[dict(rfilename="model.safetensors")], gguf=None, tags=[]), ""

    market.request = public
    assert "授权" in (await market.detail({"repo": "test/Gated"}))["blocked"]
    assert "掩码" in (await market.detail({"repo": "test/Bert"}))["blocked"]
    assert (await market.detail({"repo": "test/Plain"}))["canFind"]
    assert not market.hub.entries


@pytest.mark.asyncio
async def test_resume_index_sandbox(tmp_path):
    app = Service(tmp_path / "db", tmp_path / "models", tmp_path / "work")
    try:
        app.hub.folder.mkdir(exist_ok=True)
        v = app.hub.variants("test/Model", row())[0]
        app.market.begin(v["id"])
        part = app.hub.folder / (".partial-" + v["sha"] + ".gguf.tmp")
        part.write_bytes(b"GGUF")
        assert Market(app.hub, app.db).transfers()[0]["offset"] == 4
        with pytest.raises(Problem):
            await app.api("shopDiscard", {"sha": v["sha"]})
        with pytest.raises(Problem):
            await app.api("shopDiscard", {"sha": "../model", "confirmed": True})
        assert part.exists()
        await app.api("shopDiscard", {"sha": v["sha"], "confirmed": True})
        assert not part.exists() and not app.market.transfers()
    finally:
        await app.close()


@pytest.mark.asyncio
async def test_size_choice_and_legacy_links(tmp_path):
    shop = Market(hub.Hub(tmp_path), None)

    async def public(url, *a, **kw):
        if url.endswith("/gpt2"):
            return row("openai-community/gpt2"), ""
        aux = {"total": 250_000_000}
        return [row("models/Large-35B-A3B-GGUF", gguf=aux), row("models/Small-500M-GGUF", gguf=aux)], ""

    shop.request = public
    assert len((await shop.browse({}))["items"]) == 2
    filtered = await shop.browse({"size": "max:1B"})
    assert [i["size"] for i in filtered["items"]] == ["500M"]
    assert (await shop.detail({"repo": "gpt2"}))["item"]["repo"] == "openai-community/gpt2"
    for invalid in ("../dot", "test/../bad", "hf_" + "x" * 30, "https://example.org/m", "bad?x=3"):
        with pytest.raises(Problem):
            await shop.detail({"repo": invalid})


@pytest.mark.asyncio
async def test_local_translation_retry_summary_and_cache(tmp_path):
    shop = Market(hub.Hub(tmp_path), None)
    req = {"repo": "vendor/model", "sha": "c" * 40, "summary": True}
    history = []

    async def card(url, *, readme):
        assert readme and "/raw/" + req["sha"] + "/" in url
        return ["Example English content.", "Second paragraph."], False

    class Engine:
        async def load(self, model, prefs):
            assert model["revision"] == "local"

        async def generate(self, messages, **kw):
            assert [m["role"] for m in messages] == ["system", "user"]
            history.append(messages[-1]["content"])
            return Prediction("English response" if len(history) == 1 else "中文答复", 10, 10, 2, 2)

    shop.request = card
    model = {"revision": "local"}
    prefs = {"ctx": 4096}
    with pytest.raises(Problem):
        await shop.translate(req, Engine(), None, prefs)
    for _ in range(2):
        translated = await shop.translate(req, Engine(), model, prefs)
        assert translated == {"text": "中文答复", "truncated": False}
    assert len(history) == 2 and "Second paragraph" in history[0] and "English response" in history[1]
    await shop.translate({**req, "summary": False}, Engine(), model, prefs)
    assert len(history) == 3 and "Second paragraph" not in history[-1]
