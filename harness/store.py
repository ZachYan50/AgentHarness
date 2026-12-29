"""SQLite is owned by the event loop. Rollback images are encrypted per user."""

import json
import sqlite3
import threading
from pathlib import Path

from .common import Problem, encode, now, seal, uid, unseal


SESSION_PAGE = 50
EVENT_PAGE = 64
_ZERO = {"count": 0, "total": 0, "time": 0.0}


def _event(row):
    return dict(seq=row["seq"], kind=row["kind"], ts=row["ts"], **json.loads(row["body"]))


def _summary(row):
    event = _event(row)
    if event["kind"] != "tool":
        return event
    # Send only the collapsed card. Keep its full, redacted copy in the log.
    args = event.pop("args", "")
    event.pop("result", None)
    event.pop("preview", None)
    if not event.get("summary"):
        try:
            fields = json.loads(args)
        except (TypeError, ValueError):
            fields = {}
        if isinstance(fields, dict):
            for key in ("query", "path", "url", "urls", "command", "action"):
                value = fields.get(key)
                if isinstance(value, str) and value:
                    event["summary"] = value[:180]
                    break
                if key == "urls" and isinstance(value, list):
                    event["summary"] = f"{len(value)} 个页面"
                    break
    return event


def _contains(column, query):
    # SQLite lower() only folds ASCII. Avoid allocating lowercased copies for
    # Chinese-only queries, which are common in long messages.
    if not any(c.isascii() and c.isalpha() for c in query):
        return f"instr({column}, ?)"
    return f"instr(lower({column}), lower(?))"


def _sessions(db, search, cursor=None, limit=-1, *, excerpts=False):
    where, params = [], []
    if cursor is not None:
        if (
            not isinstance(cursor, list)
            or len(cursor) != 3
            or cursor[0] not in (0, 1)
            or type(cursor[1]) is not int
            or not isinstance(cursor[2], str)
        ):
            raise Problem("会话列表位置无效，请重新搜索。")
        where.append("(pin,updated,id) < (?,?,?)")
        params.extend(cursor)
    sql = "SELECT * FROM sessions"
    if search:
        # Match only the actual conversation. A tool payload and metadata
        # must never appear as an unexpected hit.
        title = _contains("title", search)
        position = _contains("json_extract(body,'$.text')", search)
        predicate = f"""sid=sessions.id AND kind IN ('user','answer') AND {position}>0"""
        where.append(f"({title}>0 OR EXISTS (SELECT 1 FROM events WHERE {predicate}))")
        params.extend((search, search))
        if excerpts:
            sql = f"""SELECT sessions.*, (SELECT seq FROM events
                       WHERE {predicate} ORDER BY seq DESC LIMIT 1) AS hit FROM sessions"""
            params.insert(0, search)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY pin DESC,updated DESC,id DESC LIMIT ?"
    return [dict(row) for row in db.execute(sql, (*params, limit))]


def _session_page(db, search, cursor, *, excerpts=False):
    rows = _sessions(db, search, cursor, SESSION_PAGE + 1, excerpts=excerpts)
    next_cursor = None
    if len(rows) > SESSION_PAGE:
        rows.pop()
        last = rows[-1]
        next_cursor = [last["pin"], last["updated"], last["id"]]
    page = dict(items=rows, cursor=next_cursor)
    if search and excerpts:
        keys = [hit for row in rows if (hit := row.pop("hit")) is not None]
        page["matches"] = _excerpts(db, keys, search)
    return page


def _excerpts(db, keys, search):
    if not keys:
        return {}
    position = _contains("json_extract(body,'$.text')", search)
    rows = db.execute(
        f"""SELECT sid,kind,seq,json_extract(body,'$.text') AS text,{position} AS pos
        FROM events WHERE seq IN ({",".join("?" for _ in keys)}) AND kind IN ('user','answer')""",
        [search, *keys],
    )
    matches = {}
    for row in rows:
        text, pos = row["text"], row["pos"] - 1
        end = pos + len(search)
        matches[row["sid"]] = dict(
            seq=row["seq"],
            kind=row["kind"],
            prefix=("…" if pos > 24 else "") + text[max(0, pos - 24) : pos],
            match=text[pos:end],
            suffix=text[end : end + 60] + ("…" if end + 60 < len(text) else ""),
        )
    return matches


class Store:
    def __init__(self, home: Path):
        self.home = home
        self._reader = None
        self._reader_lock = threading.Lock()
        self._closed = False
        home.mkdir(mode=0o700, exist_ok=True, parents=True)
        self.db = sqlite3.connect(home / "harness.db", isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA foreign_keys=ON;
        PRAGMA secure_delete=ON;
        CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY,v TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,title TEXT,workspace TEXT,updated INTEGER,pin INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, sid TEXT REFERENCES sessions ON DELETE CASCADE,
          kind TEXT, body TEXT, ts INTEGER);
        CREATE INDEX IF NOT EXISTS session_events ON events(sid,seq);
        CREATE INDEX IF NOT EXISTS event_kind ON events(sid,kind,seq);
        CREATE INDEX IF NOT EXISTS recent_sessions ON sessions(pin DESC,updated DESC,id DESC);
        CREATE TRIGGER IF NOT EXISTS event_timestamp AFTER INSERT ON events
        BEGIN
          UPDATE sessions SET updated=NEW.ts WHERE id=NEW.sid;
        END;
        CREATE TABLE IF NOT EXISTS undo(id TEXT PRIMARY KEY,sid TEXT REFERENCES sessions ON DELETE CASCADE,
          spec TEXT, original BLOB);
        """)

    def close(self):
        self._closed = True
        with self._reader_lock:
            if self._reader is not None:
                self._reader.close()
                self._reader = None
        self.db.close()

    def get(self, k, default=None):
        row = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return json.loads(row["v"]) if row else default

    def put(self, k, v):
        self.db.execute("INSERT OR REPLACE INTO kv VALUES(?,?)", (k, encode(v)))

    def sessions(self, search=""):
        return _sessions(self.db, search)

    def session_page(self, search="", cursor=None):
        return _session_page(self.db, search, cursor)

    def search_page(self, search, cursor):
        """Run a full-text substring scan outside the application loop, on a separate reader."""
        # asyncio workers can change between calls. A lock gives the read-only
        # connection a single owner, also during shutdown or caller cancellation.
        with self._reader_lock:
            if self._closed:
                raise Problem("会话库已关闭。")
            if self._reader is None:
                uri = (self.home / "harness.db").absolute().as_uri() + "?mode=ro"
                self._reader = sqlite3.connect(uri, uri=True, check_same_thread=False)
                self._reader.row_factory = sqlite3.Row
                self._reader.execute("PRAGMA mmap_size=33554432")
                self._reader.set_progress_handler(lambda: int(self._closed), 5000)
            with self._reader as db:
                # End each snapshot promptly. A long-lived read transaction
                # would hide later messages and inhibit WAL checkpointing.
                db.execute("BEGIN")
                return _session_page(db, search, cursor, excerpts=True)

    def message_text(self, sid, seq):
        row = self.db.execute(
            """SELECT json_extract(body,'$.text') FROM events
            WHERE sid=? AND seq=? AND kind IN ('user','answer')""",
            (sid, seq),
        ).fetchone()
        if not row:
            raise Problem("消息已不存在，请重新搜索。")
        return row[0]

    def session(self, sid):
        r = self.db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        if not r:
            raise Problem("会话已不存在。")
        return dict(r)

    def create(self, title, workspace):
        sid = uid()
        self.db.execute(
            "INSERT INTO sessions(id,title,workspace,updated) VALUES (?,?,?,?)",
            (sid, title, str(workspace), now()),
        )
        return sid

    def edit(self, sid, title, pin):
        self.db.execute("UPDATE sessions SET title=?,pin=? WHERE id=?", (title, int(bool(pin)), sid))

    def delete(self, sid):
        self.db.execute("DELETE FROM sessions WHERE id=?", (sid,))

    def log(self, sid, kind, **data):
        ts = now()
        seq = self.db.execute(
            "INSERT INTO events(sid,kind,body,ts) VALUES(?,?,?,?)", (sid, kind, encode(data), ts)
        ).lastrowid
        return dict(seq=seq, kind=kind, ts=ts, **data)

    def events(self, sid, after=0, *, limit=-1, compact=False):
        rows = self.db.execute(
            "SELECT * FROM events WHERE sid=? AND seq>? ORDER BY seq LIMIT ?", (sid, after, limit)
        )
        view = _summary if compact else _event
        return [view(row) for row in rows]

    def tool_detail(self, sid, seq):
        row = self.db.execute(
            "SELECT body FROM events WHERE sid=? AND seq=? AND kind='tool'", (sid, seq)
        ).fetchone()
        if not row:
            raise Problem("该操作记录不存在或已被删除。")
        data = json.loads(row["body"])
        return {key: data[key] for key in ("args", "result", "preview") if key in data}

    def event_page(self, sid, before=None):
        """Return the most recent turns before a stable, exclusive event cursor."""
        session = self.session(sid)
        bound = (1 << 63) - 1 if before is None else before
        if type(bound) is not int or not 0 < bound <= (1 << 63) - 1:
            raise Problem("会话记录位置无效，请重新打开会话。")
        rows = self.db.execute(
            "SELECT * FROM events WHERE sid=? AND seq<? ORDER BY seq DESC LIMIT ?",
            (sid, bound, EVENT_PAGE + 1),
        ).fetchall()
        more = len(rows) > EVENT_PAGE
        stats = _ZERO.copy()
        if more:
            rows.pop()
            # Do not split the oldest turn unless it alone exceeds the page limit.
            start = next((i for i in range(len(rows) - 1, -1, -1) if rows[i]["kind"] == "user"), None)
            if start is not None:
                rows = rows[: start + 1]
            first = rows[-1]["seq"]
            stats["count"] = self.db.execute(
                "SELECT count(*) FROM events WHERE sid=? AND kind='tool' AND seq<?", (sid, first)
            ).fetchone()[0]
            stats["total"], stats["time"] = self.db.execute(
                """SELECT total(ifnull(json_extract(body,'$.inputs'),0) + ifnull(json_extract(body,'$.outputs'),0)),
                   total(json_extract(body,'$.elapsed'))
                   FROM events WHERE sid=? AND kind='usage' AND seq<?""",
                (sid, first),
            ).fetchone()
        return dict(items=[_summary(row) for row in reversed(rows)], more=more, earlier=stats, session=session)

    def recent_requests(self, sid):
        rows = self.db.execute(
            "SELECT body FROM events WHERE sid=? AND kind='user' ORDER BY seq DESC LIMIT 15", (sid,)
        )
        return [json.loads(row["body"]).get("text", "") for row in rows]

    def source(self, sid, seq, number):
        row = self.db.execute(
            "SELECT body FROM events WHERE sid=? AND seq=? AND kind='answer'", (sid, seq)
        ).fetchone()
        if row:
            data = json.loads(row["body"])
            for item in data.get("sources", []):
                if item["id"] == number:
                    return item["url"]
        raise Problem("未找到这个回复的来源链接。")

    def history(self, sid, chars=20000):
        """Keep complete user/answer pairs and compact file references, never orphan tool messages."""
        rows = self.db.execute(
            """SELECT kind,body FROM events WHERE sid=? AND kind IN ('user','answer','tool','undo','error','stop')
                                 ORDER BY seq DESC LIMIT 100""",
            (sid,),
        )
        messages, pair, notes = [], None, []
        for r in rows:
            data = json.loads(r["body"])
            if r["kind"] == "tool" and data.get("artifact"):
                notes.append(data["artifact"])
            elif r["kind"] == "undo":
                notes.append("已撤销 " + data["path"])
            elif r["kind"] == "answer":
                pair = data["text"]
            elif r["kind"] == "user":
                if pair:
                    result = pair + ("\n记录（历史状态，需复查）：" + "、".join(notes[::-1]) if notes else "")
                    chars -= len(data["text"]) + len(result)
                    if chars < 0:
                        break
                    messages[0:0] = [
                        dict(role="user", content=data["text"]),
                        dict(role="assistant", content=result),
                    ]
                pair, notes = None, []
        return messages

    def save_undo(self, sid, spec, original):
        ident = uid()
        self.db.execute(
            "INSERT INTO undo VALUES(?,?,?,?)",
            (ident, sid, encode(spec), seal(original, self.home) if original is not None else None),
        )
        return ident

    def get_undo(self, sid, ident):
        r = self.db.execute("SELECT * FROM undo WHERE id=? AND sid=?", (ident, sid)).fetchone()
        if not r:
            raise Problem("这项更改已撤销或备份已失效。")
        return json.loads(r["spec"]), unseal(r["original"], self.home) if r["original"] else None

    def drop_undo(self, ident):
        self.db.execute("DELETE FROM undo WHERE id=?", (ident,))
