import json
import httpx
import pytest

from harness import research, search_api, websearch
from harness.common import Problem, clean
from harness.research import Research
from harness.search_api import BRAVE, DEEPSEEK, SearchKeys
from harness.service import Service
from harness.routing import public_terms


def dummy(name):
    return ("bsk_" if name == BRAVE else "sk-") + "x" * 32


def row(i):
    return dict(title="Example docs", url=f"https://docs{i}.example.org/page", rank=10, snippet="Example")


def test_key_lifecycle(tmp_path):
    keys = SearchKeys(tmp_path)
    with pytest.raises(Problem):
        keys.save("../unsafe", dummy(BRAVE))
    for name in (BRAVE, DEEPSEEK):
        k = dummy(name)
        keys.save(name, k)
        assert k.encode() not in keys.path(name).read_bytes()
        assert SearchKeys(tmp_path).get(name) == k
        assert k not in clean("测试" + k)
        with pytest.raises(Problem):
            keys.save(name, "broken")
        assert keys.get(name) == k
        keys.save(name, None)
        assert not keys.status()[name]


@pytest.mark.asyncio
async def test_preferences_and_state(tmp_path):
    app = Service(tmp_path / "home", tmp_path / "models", tmp_path / "work")
    try:
        snap = await app.api("saveSearchKey", dict(provider=BRAVE, key=dummy(BRAVE)))
        assert snap["searchKeys"][BRAVE]
        assert dummy(BRAVE) not in json.dumps(snap)
        for k in ["braveSafe", "searchMode"]:
            with pytest.raises(Problem):
                await app.api("prefs", {k: "test"})
        for mode in ("smart", "deep"):
            await app.api("prefs", dict(searchMode=mode))
            assert app.prefs["searchMode"] == mode
        for retired in ("free", "unknown"):
            with pytest.raises(Problem):
                await app.api("prefs", dict(searchMode=retired))
        await app.api("removeSearchKey", dict(provider=BRAVE))
        assert not app.snapshot()["searchKeys"][BRAVE]
    finally:
        await app.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("name", [BRAVE, DEEPSEEK])
async def test_headers_and_redirects(tmp_path, monkeypatch, name):
    keys = SearchKeys(tmp_path)
    keys.save(name, dummy(name))
    calls = []

    def handle(req):
        calls.append(req)
        assert req.url.scheme == "https" and str(req.url).startswith(search_api.ENDPOINTS[name])
        if name == BRAVE:
            assert req.headers["X-Subscription-Token"] == dummy(name)
            assert req.url.params["safesearch"] == "off" and req.url.params["search_lang"] == "zh-hans"
        else:
            assert req.headers["Authorization"] == "Bearer " + dummy(name)
            assert json.loads(req.content) == dict(query="示例", count=10, need_content=False)
        return httpx.Response(302, headers={"Location": "https://example.com/"})

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(handle), **kw))
    with pytest.raises(Problem, match="302"):
        await search_api.request(keys, name, "示例", "off")
    assert len(calls) == 1
    for unsafe in ("D:\\私人\\文件", dummy(name), "密码：123456", "我电脑上的文件"):
        with pytest.raises(Problem):
            await search_api.request(keys, name, unsafe)
    assert len(calls) == 1


def test_parsers():
    bad = [
        dict(title="x", url=u)
        for u in ["file:///D:/my", "http://127.0.0.1/", "https://user@example.org/", "/x"]
    ]
    good = {**row(1), "title": "Example <strong>docs</strong>"}
    b = search_api.parse(BRAVE, dict(web=dict(results=bad + [dict(good, description="text &amp; more")])))
    d = search_api.parse(DEEPSEEK, dict(results=[dict(good, summary="text & more")]))
    assert len(b) == len(d) == 1 and b[0]["snippet"] == d[0]["snippet"] == "text & more"
    assert "strong" not in b[0]["title"] and not b[0].get("read")


@pytest.fixture
def rig(monkeypatch, tmp_path):
    engine = Research(tmp_path)
    for name in (BRAVE, DEEPSEEK):
        engine.keys.save(name, dummy(name))
    web = websearch.WebSearch()

    async def enrich(r, q):
        return {**r, "read": True, "excerpt": "Example 1.2.3 released."}

    async def allow(url):
        return True

    monkeypatch.setattr(research, "public_address", allow)
    web.enrich = enrich
    return engine, web


@pytest.mark.asyncio
async def test_smart_deep_cache_and_duplicates(monkeypatch, rig):
    engine, web = rig
    calls = []

    async def search(keys, name, q, safe):
        calls.append((name, q))
        return [row(1), dict(row(1), url=row(1)["url"] + "?utm_source=repeat"), row(2)]

    monkeypatch.setattr(search_api, "request", search)
    q = public_terms("深度调研 Example 的价格，附上来源")
    assert q == "Example 的价格" and research.expand(q)[0] == "Example pricing"

    async def run(mode="smart", safe="moderate"):
        return await engine.search(web, q, mode, safe, lambda _: None)

    result = await run()
    assert len(result["results"]) == 2 and calls == [(BRAVE, q)]
    assert (await run())["cached"] and len(calls) == 1
    assert not (await run(safe="off"))["cached"] and len(calls) == 2
    calls.clear()
    d = await run("deep")
    assert set(calls) == {(DEEPSEEK, q), (DEEPSEEK, "Example pricing")}
    assert d["check"] == dict(pages=2, hosts=2, shared=["1.2.3"])
    assert "1.2.3" in websearch.passages(json.dumps(d))
    assert (await run("deep", "off"))["cached"]
    assert (await run())["providers"] == [BRAVE]
    with pytest.raises(Problem):
        await engine.search(web, "测试" + dummy(BRAVE), "deep", "off", lambda _: None)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,name", [("smart", BRAVE), ("deep", DEEPSEEK)])
@pytest.mark.parametrize("failure", ["empty", "limited", "timeout", "nokey", "invalid"])
async def test_search_never_switches_on_failure(monkeypatch, rig, mode, name, failure):
    engine, web = rig
    calls = []
    if failure == "nokey":
        engine.keys.save(name, None)
    if failure == "invalid":
        engine.keys.path(name).write_bytes(b"invalid")

    async def fake(keys, provider, q, safe):
        calls.append(provider)
        keys.get(provider)
        if failure == "limited":
            raise Problem(provider + " HTTP 429")
        if failure == "timeout":
            raise TimeoutError()
        return []

    monkeypatch.setattr(search_api, "request", fake)
    with pytest.raises(Problem, match=name):
        await engine.search(web, "Python 最新版本", mode, "moderate", lambda _: None)
    assert not engine.cache
    assert set(calls) == (set() if failure == "nokey" else {name})


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,name", [("smart", BRAVE), ("deep", DEEPSEEK)])
@pytest.mark.parametrize(
    "query", ["GitHub llama.cpp", "Hugging Face Qwen3 GGUF", "Example 的价格", "Python 最新版本"]
)
async def test_single_search_provider_for_all_queries(monkeypatch, rig, mode, name, query):
    engine, web = rig
    calls = []

    async def fake(keys, provider, q, safe):
        calls.append(provider)
        return [row(1)]

    async def no_read(row, q):
        return row

    monkeypatch.setattr(search_api, "request", fake)
    web.enrich = no_read
    response = await engine.search(web, query, mode, "strict", lambda _: None)
    assert set(calls) == {name}
    assert response["providers"] == [name]
    assert "摘要" in response["warning"]
    assert not engine.cache


@pytest.mark.asyncio
async def test_official_only_from_returned_urls(monkeypatch, rig):
    engine, _ = rig
    official = "https://www.python.org/downloads/"
    other = "https://www.python.org.example.net/downloads/"

    async def fake(keys, name, q, safe):
        return [dict(row(1), url=other), dict(row(2), url=official)]

    monkeypatch.setattr(search_api, "request", fake)
    web = websearch.WebSearch(engine)

    async def source(url, *a, **kw):
        return dict(url=url, read=True, title="Python", excerpt="Download Python 3.12.7")

    web.read = source
    result = await web.search("Python 最新版本")
    assert result["providers"] == [BRAVE]
    assert [r["url"] for r in result["results"] if r["official"]] == [official]

    async def redirect(url, *a, **kw):
        return await source(other)

    web.read = redirect
    engine.cache.clear()
    result = await web.search("Python 最新版本")
    assert not any(r["official"] for r in result["results"])


@pytest.mark.asyncio
async def test_migration(tmp_path):
    args = tmp_path / "state", tmp_path / "models", tmp_path / "work"
    app = Service(*args)
    app.db.put("prefs", dict(searchMode="free", mode="read", theme="dark"))
    await app.close()
    app = Service(*args)
    try:
        assert (
            app.prefs["searchMode"] == "smart" and app.prefs["mode"] == "read" and app.prefs["theme"] == "dark"
        )
        assert app.db.get("prefs")["searchMode"] == "smart"
    finally:
        await app.close()


def test_download_not_future_schedule():
    q = "Python 最新版本"
    doc = (
        '<header><a class="button">Download Python 3.12.4</a></header><main>'
        + "".join(f"<p>Python 3.{n} release schedule</p>" for n in range(13, 30))
        + "</main>"
    )
    _, excerpt = websearch.page_text(doc, q, 500)
    rows = [dict(id=1, provider="官网", url="https://www.python.org/downloads/", read=True, excerpt=excerpt)]
    assert websearch.explicit_build(q, rows) == ("Python 3.12.4", 1)
    assert not websearch.explicit_build("Python 最新版本对比", rows)
    assert not websearch.explicit_build(q, [dict(rows[0], provider=BRAVE)])


def test_model_sources_and_unsupported_version():
    rows = [
        dict(id=1, read=True, url="https://docs.example.org/item/", title="Manual", excerpt="Version v1.2.1")
    ]
    answer = websearch.validate_answer("版本 v2.1.4，见 https://docs.example.org/item [1]", "查询", rows)
    assert "未在本次网页摘录" in answer and "https://docs.example.org/item/" in answer
    assert "未在本次网页摘录" not in websearch.validate_answer("版本 v1.2.1", "查询", rows)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,name,prefix", [("smart", BRAVE, "深度调研"), ("deep", DEEPSEEK, "智能搜索")])
async def test_settings_own_routing_even_when_prompt_names_other_mode(
    tmp_path, monkeypatch, mode, name, prefix
):
    from harness.agent import Runner

    app = Service(tmp_path / "state", tmp_path / "models", tmp_path / "work")
    calls = []

    async def fake(keys, provider, q, safe):
        calls.append(provider)
        raise Problem(provider + " 服务限流")

    monkeypatch.setattr(search_api, "request", fake)
    try:
        for provider in (BRAVE, DEEPSEEK):
            app.research.keys.save(provider, dummy(provider))
        await app.api("prefs", dict(searchMode=mode))
        sid = app.db.create("fixture", app.workspace)

        def runner():
            return Runner(
                app.db,
                app.engine,
                sid,
                {"name": "test"},
                app.prefs,
                prefix + " GitHub llama.cpp",
                app.available_skills(),
                "",
                "read",
                research=app.research,
            )

        r = runner()
        await r.run()
        assert calls and set(calls) == {name}
        answer = app.db.events(sid)[-1]
        assert name in answer["text"] and not answer.get("suggest")
        calls.clear()
        app.research.keys.save(name, None)
        await runner().run()
        answer = app.db.events(sid)[-1]
        assert not calls and answer.get("suggest") == "settings" and name in answer["text"]
        with pytest.raises(Problem):
            app.db.source(sid, answer["seq"], 0)
    finally:
        await app.close()


@pytest.mark.asyncio
async def test_best_duplicate_and_one_address_lookup_per_origin(monkeypatch):
    calls = []

    async def valid(url):
        calls.append(url)
        return not url.startswith("https://other.example/")

    monkeypatch.setattr(research, "public_address", valid)
    base = {"rank": 5, "title": "Release", "snippet": "info"}
    urls = ["https://docs.example.org/p?utm_source=ad", "https://docs.example.org/q", "https://other.example/q"]
    rows = [dict(base, url=link) for link in urls]
    rows.append(dict(base, url="https://docs.example.org/p", official=True, rank=1))
    selected = await research.select(rows, ["Release"])
    assert len(calls) == 2
    assert [r["url"] for r in selected] == ["https://docs.example.org/p", urls[1]]
    assert selected[0]["official"]


@pytest.mark.asyncio
async def test_ui_preferences_do_not_expire_valid_search(tmp_path):
    from harness.service import Service

    app = Service(tmp_path / "data", tmp_path / "models", tmp_path / "work")
    try:
        app.research.cache["entry"] = (1, {})
        await app.api("prefs", {"theme": "dark"})
        assert "entry" in app.research.cache
        await app.api("prefs", {"searchMode": "deep"})
        assert not app.research.cache
    finally:
        await app.close()
