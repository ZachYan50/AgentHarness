"""Scaling, compatibility and cursor invariants for the desktop bridge."""

import asyncio
import io
import struct
import json
import sqlite3
import threading

import pytest

from harness.common import Problem
from harness.models import Header, Library, inspect_model
from harness.service import Service
from harness.store import EVENT_PAGE, SESSION_PAGE, Store
from tests.test_hub import tiny_gguf


@pytest.fixture
def db(tmp_path):
    store = Store(tmp_path / "中文 目录 # 100%")
    try:
        yield store
    finally:
        store.close()


def test_session_cursor_handles_ties_pins_and_exact_text(db):
    with db.db:
        db.db.execute("BEGIN")
        for i in range(2 * SESSION_PAGE + 17):
            sid = db.create(f"工作 {i}", db.home)
            db.log(sid, "user", text="What is 13?", model="invisible-uuid")
            db.log(sid, "tool", result="tool-data")
            db.log(sid, "answer", text="任意一段文字\n换行")
        db.db.execute("UPDATE sessions SET updated=10")
        db.db.execute("UPDATE sessions SET pin=1 WHERE rowid<62")
    order = db.sessions()
    assert order[0]["pin"] and not order[-1]["pin"]
    assert not db.sessions("invisible-uuid")
    assert not db.sessions("tool-data")
    assert db.sessions("WHAT") == db.sessions("段文字\n换") == order
    seen = []
    cursor = None
    while True:
        result = db.search_page("一段", cursor)
        matches = result.pop("matches")
        assert result == db.session_page(cursor=cursor)
        assert set(matches) == {x["id"] for x in result["items"]}
        assert all(x["match"] == "一段" for x in matches.values())
        assert len(result["items"]) <= SESSION_PAGE
        seen.extend(result["items"])
        cursor = result["cursor"]
        if not cursor:
            break
    assert order == seen
    for cursor in ([], 4, ["1", 0, 3], [1, 2, 3], ["q", 0, "abc"]):
        with pytest.raises(Problem):
            db.session_page(cursor=cursor)


def test_event_cursor_earlier_totals_and_lazy_details(db):
    sid = db.create("test", "work")
    other = db.create("other", "work")
    for i in range(80):
        db.log(sid, "user", text=str(i))
        db.log(other, "user", text="其他记录")
        db.log(sid, "usage", inputs=17, outputs=9, elapsed=0.75, turn=str(i))
        tool = db.log(
            sid, "tool", args=json.dumps(dict(path="表格.csv")), result="result" * 1000, preview="preview"
        )
        db.log(sid, "answer", text="完成")
    original = db.events(sid)
    page = db.event_page(sid)
    assert page["items"][0]["kind"] == "user" and page["more"]
    assert "result" not in page["items"][-2] and page["items"][-2]["summary"] == "表格.csv"
    assert db.tool_detail(sid, tool["seq"])["result"] == "result" * 1000
    for sid2, seq in [(other, tool["seq"]), (sid, tool["seq"] + 1)]:
        with pytest.raises(Problem):
            db.tool_detail(sid2, seq)
    db.log(sid, "user", text="concurrent new turn")
    loaded = []
    while True:
        assert len(page["items"]) <= EVENT_PAGE
        loaded = page["items"] + loaded
        earlier = 80 - len(loaded) // 4
        assert page["earlier"] == dict(count=earlier, total=26 * earlier, time=0.75 * earlier)
        if not page["more"]:
            break
        page = db.event_page(sid, loaded[0]["seq"])
    assert [e["seq"] for e in loaded] == [e["seq"] for e in original]
    assert db.events(sid, original[-1]["seq"])[0]["text"] == "concurrent new turn"
    with pytest.raises(Problem):
        db.event_page(sid, -1)
    db.delete(sid)
    with pytest.raises(Problem):
        db.tool_detail(sid, tool["seq"])


def test_timeline_existing_database_and_atomic_timestamp(tmp_path, monkeypatch):
    f = tmp_path / "harness.db"
    with sqlite3.connect(f) as legacy:
        legacy.executescript("""
          CREATE TABLE sessions(id TEXT PRIMARY KEY,title TEXT,workspace TEXT,updated INTEGER,pin INTEGER DEFAULT 0);
          CREATE TABLE events(seq INTEGER PRIMARY KEY, sid TEXT REFERENCES sessions ON DELETE CASCADE,kind TEXT,body TEXT,ts INTEGER);
          INSERT INTO sessions VALUES('s','旧版','work',4,0);
          INSERT INTO events VALUES(38,'s','user','{"text":"旧记录"}',4);
        """)
    legacy.close()
    db = Store(tmp_path)
    try:
        assert db.event_page("s")["items"][0]["text"] == "旧记录"
        monkeypatch.setattr("harness.store.now", lambda: 300)
        db.log("s", "answer", text="新答复")
        assert db.session("s")["updated"] == 300
        db.db.execute("CREATE TRIGGER fault BEFORE UPDATE ON sessions BEGIN SELECT raise(ABORT,'cancel'); END;")
        with pytest.raises(sqlite3.IntegrityError):
            db.log("s", "answer", text="不应写入")
        assert [e["seq"] for e in db.events("s")] == [38, 39]
    finally:
        db.close()


@pytest.mark.asyncio
async def test_nonblocking_search_bounded_pulse_and_state(tmp_path, monkeypatch):
    app = Service(tmp_path / "data", tmp_path / "models", tmp_path / "work")
    release = threading.Event()
    started = threading.Event()
    search = app.db.search_page

    def slow_search(*args):
        started.set()
        assert release.wait(5)
        return search(*args)

    try:
        for i in range(SESSION_PAGE + 2):
            sid = app.db.create(str(i), tmp_path)
        for _ in range(EVENT_PAGE + 3):
            app.db.log(sid, "tool", args="{}", result="large")
        monkeypatch.setattr(app.db, "search_page", slow_search)
        query = asyncio.create_task(app.api("sessionPage", {"q": "2"}))
        assert await asyncio.to_thread(started.wait, 2)
        state = await app.api("state", {})
        assert state["moreSessions"] and len(state["sessions"]) == SESSION_PAGE
        pulse = await app.api("pulse", {"sid": sid})
        assert pulse["moreEvents"] and len(pulse["events"]) == EVENT_PAGE
        assert not any("result" in item for item in pulse["events"])
        pulse = await app.api("pulse", {"sid": sid, "after": pulse["events"][-1]["seq"]})
        assert not pulse["moreEvents"] and len(pulse["events"]) == 3
        release.set()
        assert (await query)["items"]
    finally:
        release.set()
        await app.close()


@pytest.mark.parametrize("size", [0, 4, 262131, 262136, 262140, 262143, 262149, 459558])
def test_gguf_token_array_crosses_chunk(size):
    words = [b"x" * size, b"", b"abcdef"]
    payload = b"".join(struct.pack("<Q", len(w)) + w for w in words)
    fp = io.BytesIO(payload + b"tail")
    header = Header(fp, len(payload) + 4)
    header.skip_strings(len(words))
    assert header.take(4) == b"tail"


@pytest.mark.parametrize(
    "data,count", [(b"", 1), (b"a" * 8, 1), (struct.pack("<Q", 9) + b"short", 1), (b"0" * 3, 999999)]
)
def test_token_arrays_fail_closed(data, count):
    with pytest.raises(Problem):
        Header(io.BytesIO(data), len(data)).skip_strings(count)


def test_scan_cache_bounded_invalidation_and_validation(db, tmp_path, monkeypatch):
    model = tmp_path / "Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
    model.write_bytes(tiny_gguf(name="Unsloth_Gguf_vfs7796s"))
    library = Library(db, tmp_path)
    assert library.selected["name"] == "Qwen3-4B-Instruct-2507"
    spy = []
    parse = Header.parse

    def check(self):
        spy.append(1)
        return parse(self)

    monkeypatch.setattr(Header, "parse", check)
    library.selected["name"] = "temporary"
    library.scan()
    assert not spy and library.selected["name"] != "temporary"
    inspect_model(model)
    assert len(spy) == 1
    library.limit = 8
    library.scan()
    assert len(spy) == 2
    for i in range(3):
        model.write_bytes(tiny_gguf(name="changed" + "x" * i))
        library.scan()
        assert library.selected["name"] == "changed" + "x" * i and len(library._cache) == 1
    model.write_bytes(b"bad header")
    library.scan()
    assert not library.items and library.errors and not library._cache


def test_search_preview_uses_last_matching_message_and_preserves_original_case(db):
    sid = db.create("模板", db.home)
    other = db.create("只匹配标题", db.home)
    db.log(sid, "user", text="TeSt")
    text = "文" * 29 + "🌱" + "Test" + "结论" * 50
    event = db.log(sid, "answer", text=text)
    tool = db.log(sid, "tool", result="TEST")
    db.log(sid, "answer", text="不相干的后续内容")
    page = db.search_page("TEST", None)
    hit = page["matches"][sid]
    assert hit["seq"] == event["seq"] and hit["kind"] == "answer" and hit["match"] == "Test"
    assert hit["prefix"].startswith("…") and hit["prefix"].endswith("🌱")
    assert hit["suffix"].endswith("…")
    assert not db.search_page("只匹配标题", None)["matches"]
    assert db.message_text(sid, hit["seq"]) == text
    for wrong, seq in ((other, hit["seq"]), (sid, tool["seq"])):
        with pytest.raises(Problem):
            db.message_text(wrong, seq)


@pytest.mark.asyncio
async def test_readonly_search_reuses_connection_without_hiding_updates(tmp_path):
    import asyncio
    import sqlite3

    db = Store(tmp_path / "查询")
    try:
        sid = db.create("第一条", db.home)
        assert not (await asyncio.to_thread(db.search_page, "新内容", None))["items"]
        reader = db._reader
        assert reader is not None and not reader.in_transaction
        db.log(sid, "answer", text="新内容")
        pages = await asyncio.gather(*(asyncio.to_thread(db.search_page, "新内容", None) for _ in range(4)))
        assert all(page["items"][0]["id"] == sid for page in pages)
        assert reader is db._reader and not reader.in_transaction
        with pytest.raises(sqlite3.OperationalError):
            reader.execute("DELETE FROM sessions")
        reader.rollback()
        db.delete(sid)
        assert not db.search_page("新内容", None)["items"]
    finally:
        db.close()
    with pytest.raises(Problem):
        db.search_page("新内容", None)
