"""Single-owner application service shared by the desktop UI and integration tests."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import time

from .agent import Runner
from .research import Research
from .search_api import SAFE, MODES as SEARCH_MODES
from .common import HOME, DEFAULT_WORKSPACE, Problem, plain, clean, uid, open_local
from .platform_desktop import Desktop
from .extensions import skills, server_spec, mcp_request
from .inference import Engine
from .hub import Hub, repository
from .market import Market, options as market_options
from .models import Library, MODEL_DIR, MODEL_LIMITS, memory
from .planner import decode_action, response_schema
from .store import EVENT_PAGE, Store
from .permissions import MODES, migrate
from .reading import LocalFiles
from .browser import public_address
from .websearch import public_url

from .workspace import Workspace, check_root


DEFAULTS = dict(
    modelLimit=4,
    acceleration="auto",
    ctx=4096,
    threads=min(4, os.cpu_count() or 4),
    steps=12,
    output=1024,
    temperature=0.45,
    groups=["web", "desktop", "shell"],
    theme="system",
    searchMode="smart",
    braveSafe="moderate",
    servers=[],
    disabled=[],
    memory="",
    idle=10,
    mode="write",
    autoNew=False,
    apps=[],
)


def settings(old, patch):
    out = {**old, **{k: v for k, v in patch.items() if k in DEFAULTS and k not in ("servers", "apps")}}
    for k, low, high in [
        ("threads", 1, os.cpu_count() or 4),
        ("steps", 2, 40),
        ("output", 128, 4096),
        ("idle", 0, 120),
    ]:
        if type(out[k]) is not int or not low <= out[k] <= high:
            raise Problem(f"{k} 必须在 {low} 到 {high} 之间。")
    if (
        type(out["modelLimit"]) is not int
        or out["modelLimit"] not in MODEL_LIMITS
        or out["acceleration"] not in ("auto", "cpu")
        or out["theme"] not in ("light", "dark", "system")
        or out["mode"] not in MODES
        or type(out["autoNew"]) is not bool
        or out["searchMode"] not in SEARCH_MODES
        or out["braveSafe"] not in SAFE
        or out["ctx"] not in (2048, 4096, 6144, 8192, 12288, 16384)
        or not 0 <= float(out["temperature"]) <= 1.3
    ):
        raise Problem("请检查设置选项。")
    out["groups"] = [x for x in ("web", "desktop", "shell") if x in out["groups"]]
    out["memory"] = plain(out["memory"], "用户偏好", 1200, True)
    return out


class Service:
    def __init__(self, home=HOME, folder=MODEL_DIR, workspace=DEFAULT_WORKSPACE):
        self.db = Store(home)
        self.workspace = Path(self.db.get("workspace", str(workspace)))
        self.default_workspace = workspace
        if self.workspace == workspace:
            workspace.mkdir(exist_ok=True, parents=True)
        stored = self.db.get("prefs", {})
        retired_search_flag = "keyless" in stored
        stored.pop("keyless", None)
        self.prefs = migrate({**DEFAULTS, **stored})
        if type(self.prefs.get("modelLimit")) is not int or self.prefs["modelLimit"] not in MODEL_LIMITS:
            self.prefs["modelLimit"] = 4
        if self.prefs.get("acceleration") not in ("auto", "cpu"):
            self.prefs["acceleration"] = DEFAULTS["acceleration"]
        threads = self.prefs.get("threads")
        if type(threads) is not int or threads < 1:
            threads = DEFAULTS["threads"]
        self.prefs["threads"] = min(threads, os.cpu_count() or 4)
        self.library = Library(self.db, folder, self.prefs["modelLimit"])
        if self.prefs["searchMode"] not in SEARCH_MODES:
            self.prefs["searchMode"] = DEFAULTS["searchMode"]
        if retired_search_flag or stored.get("searchMode", "smart") != self.prefs["searchMode"]:
            self.db.put("prefs", self.prefs)
        self.skills = skills(home)
        self.engine = Engine()
        self.hub = Hub(folder, self.prefs["modelLimit"])
        self.market = Market(self.hub, self.db)
        self.research = Research(self.db.home)
        self.search_lock = asyncio.Lock()
        self._changing = None
        self._closing = False
        self.runner = None
        self.loading = None
        self.pick = None
        self.attention = None
        self.hotkey = False
        self.targets = {}
        self.ticker = asyncio.create_task(self.maintenance())

    async def maintenance(self):
        while True:
            await asyncio.sleep(10)
            idle = self.prefs["idle"]
            if (
                idle
                and self.engine.ready
                and not self.active
                and not self.loading
                and not self._changing
                and time.monotonic() - self.engine.last_use > idle * 60
            ):
                self._changing = asyncio.current_task()
                try:
                    await self.engine.close()
                finally:
                    self._changing = None

    @property
    def active(self):
        return self.runner if self.runner and self.runner.task and not self.runner.task.done() else None

    def stop(self):
        if self.active:
            self.active.cancel()
        if self.loading:
            self.loading.cancel()

    async def close(self):
        self._closing = True
        self.ticker.cancel()
        self.stop()
        waiting = {self.ticker}
        if self.active:
            waiting.add(self.active.task)
        if self._changing and self._changing is not asyncio.current_task():
            if not self.loading and self._changing is not self.ticker:
                self._changing.cancel()
            waiting.add(self._changing)
        await asyncio.gather(*waiting, return_exceptions=True)
        try:
            await self.market.close()
        finally:
            try:
                await self.engine.close()
            finally:
                self.db.close()

    async def _job(self, operation, cancelled="已取消。"):
        """All cancellable foreground jobs share one owner and one stop path."""
        self.loading = asyncio.create_task(operation)
        try:
            return await self.loading
        except asyncio.CancelledError:
            if self._closing:
                raise
            raise Problem(cancelled) from None
        finally:
            self.loading = None

    def _release_runner(self, task):
        # The transcript is durable. Release large tool results, images and prompts
        # as soon as the turn ends, even if the app stays open for hours.
        if self.runner and self.runner.task is task:
            self.runner = None

    def available_skills(self):
        return {s["id"]: s for s in self.skills if s["id"] not in self.prefs["disabled"]}

    def snapshot(self):
        recent = self.db.session_page()
        return dict(
            platform="windows",
            models=self.library.items,
            errors=self.library.errors,
            selected=self.db.get("model", ""),
            folder=str(self.library.folder),
            workspace=str(self.workspace),
            settings=self.prefs,
            transfer=self.hub.progress,
            memory=memory(),
            engine=self.engine.status(),
            skills=self.skills,
            sessions=recent["items"],
            moreSessions=bool(recent["cursor"]),
            live=self.active.live if self.active else None,
            hotkey=self.hotkey,
            searchKeys=self.research.keys.status(),
        )

    def prefs_put(self, data):
        self.prefs = {**self.prefs, **data}
        self.db.put("prefs", self.prefs)

    async def dialog(self, kind, directory=""):
        if not self.pick:
            raise Problem("请在桌面客户端使用文件选择器。")
        return await asyncio.to_thread(self.pick, kind, directory)

    async def delete_model(self, data):
        item = self.library.deletion_target(data)
        if any(m["id"] == self.engine.loaded and m["revision"] == item["revision"] for m in self.library.items):
            await self.engine.close()
        self.library.delete(data)

    async def load(self, diagnose=False):
        await self.engine.load(self.library.selected, self.prefs)
        if not diagnose:
            return self.engine.status()
        choices = ["read_text", "list_files", "write_text"]
        result = await self.engine.generate(
            [
                {
                    "role": "system",
                    "content": "仅输出一个 JSON 工具调用。read_text(path) 读取，list_files() 列出，write_text(path,content) 写入。",
                },
                {"role": "user", "content": "请读取 demo.txt。"},
            ],
            schema=response_schema(choices),
            limit=100,
        )
        name, args = decode_action(result.text, choices)
        return dict(
            ok=name == "read_text" and args.get("path") in ("demo.txt", "./demo.txt"),
            backend=self.engine.status()["backend"],
            speed=result.speed,
            elapsed=result.elapsed,
            outputs=result.outputs,
            choice=name,
        )

    async def start(self, data):
        if not self.library.selected:
            raise Problem("请先选择本地模型。")
        text = plain(data.get("text", ""), "任务", 18000)
        mode = data.get("mode", self.prefs["mode"])
        if mode not in MODES:
            raise Problem("未知执行模式。")
        skill = data.get("skill", "")
        if skill and skill not in self.available_skills():
            raise Problem("此技能已停用。")
        selected_window = None
        system = data.get("system", False) is True
        if system and (mode != "write" or data.get("target")):
            raise Problem("本轮系统工具必须在工作区内修改模式单独开启，不能与指定窗口一起使用。")
        if data.get("target"):
            if mode == "chat" or "desktop" not in self.prefs["groups"]:
                raise Problem("指定窗口需要启用桌面工具并选择只读或工作区内修改。")
            selected_window = self.targets.get(data["target"])
            if not selected_window:
                raise Problem("窗口选择已过期，请重新选择。")
            await asyncio.to_thread(Desktop(selected_window).windows)
            if self.active or self.loading or self.targets.get(data["target"]) is not selected_window:
                raise Problem("窗口选择已过期，请重新选择。")
        sid = data.get("sid", "")
        if sid:
            self.db.session(sid)
        else:
            check_root(self.workspace, self.db.home)
            sid = self.db.create(clean(text.splitlines()[0][:46]), self.workspace)
        self.runner = Runner(
            self.db,
            self.engine,
            sid,
            self.library.selected,
            self.prefs,
            clean(text),
            self.available_skills(),
            skill,
            mode,
            selected_window,
            system=system,
            research=self.research,
        )
        if mode != self.prefs["mode"]:
            self.prefs_put(dict(mode=mode))
        self.targets.clear()
        self.runner.attention = self.attention
        self.runner.task = asyncio.create_task(self.runner.run())
        self.runner.task.add_done_callback(self._release_runner)
        return sid

    async def api(self, method, data):
        if self._closing:
            raise Problem("应用正在关闭。")
        sid = data.get("sid", "")
        if method == "state":
            return self.snapshot()
        if method == "shopOptions":
            return dict(**market_options(), favorites=self.market.favorite({}))
        if method == "shopFavorite":
            return self.market.favorite(data)
        if method == "shopList":
            return await self.market.browse(data)
        if method == "shopDetail":
            return await self.market.detail(data)
        if method == "shopCard":
            return await self.market.card(data)
        if method == "shopSource":
            repo = repository(plain(data.get("repo"), "模型名称", 180), allow_alias=True)
            await asyncio.to_thread(open_local, "https://huggingface.co/" + repo)
            return True
        if method == "pulse":
            events = (
                self.db.events(sid, int(data.get("after", 0)), limit=EVENT_PAGE + 1, compact=True)
                if sid
                else []
            )
            return dict(
                transfer=self.hub.progress,
                live=self.active.live if self.active else None,
                engine=self.engine.status(),
                events=events[:EVENT_PAGE],
                moreEvents=len(events) > EVENT_PAGE,
                memory=memory(),
            )
        if method == "sessionPage":
            query = plain(data.get("q", ""), "会话关键词", 200, True)
            cursor = data.get("cursor")
            if query:
                async with self.search_lock:
                    return await asyncio.to_thread(self.db.search_page, query, cursor)
            return self.db.session_page(cursor=cursor)
        if method == "eventPage":
            return self.db.event_page(sid, data.get("before"))
        if method == "messageText":
            return self.db.message_text(sid, data.get("seq"))
        if method == "toolDetail":
            return self.db.tool_detail(sid, data.get("seq"))
        if method == "stop":
            self.stop()
            return True
        if method == "approve":
            if not self.active or sid != self.active.sid:
                raise Problem("任务已结束。")
            self.active.decide(data["token"], data["allow"])
            return True
        if method == "source":
            link = public_url(self.db.source(sid, int(data["seq"]), int(data["number"])))
            if not link or clean(link) != link or not await public_address(link):
                raise Problem("此来源不是可以打开的公开网址，或当前网络不可用。")
            await asyncio.to_thread(open_local, link)
            return True
        if method == "open":
            target = data.get("target")
            if target == "skills":
                folder = self.db.home / "skills"
            elif target == "models":
                folder = self.library.folder
                folder.mkdir(parents=True, exist_ok=True)
            else:
                folder = check_root(self.db.session(sid)["workspace"] if sid else self.workspace, self.db.home)
                if data.get("path") and sid:
                    folder = Workspace(folder, self.db, sid).path(data["path"], True).parent
            if folder.is_dir():
                await asyncio.to_thread(open_local, str(folder))
                return True
            raise Problem("文件夹不可用。")
        if method == "files":
            root = self.db.session(sid)["workspace"] if sid else self.workspace
            return await asyncio.to_thread(Workspace(root, self.db, sid).list, ".", 4)
        if method == "edit":
            self.db.edit(sid, plain(data["title"], "标题", 100), data["pin"])
            return self.db.session(sid)
        # Keep polling, approvals and cancellation responsive while a native
        # dialog, model switch or workspace operation is awaiting the OS.
        if self.active or self.loading or self._changing:
            raise Problem("请先停止或等待当前任务结束。")
        self._changing = asyncio.current_task()
        try:
            return await self._change(method, data, sid)
        finally:
            self._changing = None

    async def _change(self, method, data, sid):
        if method == "reference":
            if data.get("mode", self.prefs["mode"]) not in ("read", "write"):
                raise Problem("请先切换到只读或工作区内修改。")
            folder = data.get("folder") is True
            root = self.db.session(sid)["workspace"] if sid else self.workspace
            raw = await self.dialog("folder" if folder else "file", str(root))
            if not raw:
                return ""
            return str(await asyncio.to_thread(LocalFiles(root).path, str(raw), not folder))
        if method == "windows":
            if "desktop" not in self.prefs["groups"]:
                raise Problem("请先在设置的工具权限中启用桌面操作。")
            options = await asyncio.to_thread(Desktop().windows)
            self.targets = {uid(): item for item in options}
            return [
                {"id": key, "title": item["title"], "pid": item["pid"]} for key, item in self.targets.items()
            ]
        if method == "send":
            return await self.start(data)
        if method == "shopTransfers":
            return self.market.transfers()
        if method == "shopDiscard":
            if data.get("confirmed") is not True:
                raise Problem("清理前请先确认。")
            return self.market.transfers(plain(data.get("sha"), "下载记录", 64))
        if method == "delete":
            self.db.delete(sid)
        elif method == "undo":
            workspace = Workspace(self.db.session(sid)["workspace"], self.db, sid)
            path = workspace.undo(data["id"])
            self.db.log(sid, "undo", path=path, undoId=data["id"])
        elif method == "workspace":
            raw = await self.dialog("folder", str(self.workspace))
            if raw:
                self.workspace = check_root(raw, self.db.home)
                self.db.put("workspace", str(self.workspace))
        elif method == "sample":
            import tempfile
            from .workspace import atomic

            parent = self.default_workspace.parent / "Examples"
            parent.mkdir(exist_ok=True, parents=True)
            demo = Path(tempfile.mkdtemp(prefix="销售样例-", dir=parent))
            atomic(
                demo / "销售记录.csv",
                "品名,类别,金额\n笔记本,文具,49.50\n台灯,电器,120.00\n铅笔,文具,8.50\n".encode("utf-8-sig"),
            )
            atomic(demo / "说明.txt", "这是一组虚构的销售记录，仅用于体验本地工具。金额单位为元。".encode())
            self.workspace = check_root(demo, self.db.home)
            self.db.put("workspace", str(self.workspace))
        elif method == "defaultWorkspace":
            self.default_workspace.mkdir(exist_ok=True, parents=True)
            self.workspace = check_root(self.default_workspace, self.db.home)
            self.db.put("workspace", str(self.workspace))
        elif method in ("saveSearchKey", "removeSearchKey"):
            if method == "saveSearchKey" and not isinstance(data.get("key"), str):
                raise Problem("请输入搜索密钥。")
            self.research.keys.save(
                data.get("provider"), data.get("key", "") if method == "saveSearchKey" else None
            )
            self.research.cache.clear()
        elif method == "scan":
            old = self.library.selected
            self.library.scan()
            if self.engine.loaded and old != self.library.selected:
                await self.engine.close()
            self.skills = skills(self.db.home)
        elif method == "import":
            raw = await self.dialog("model", str(self.library.folder))
            if raw:
                self.library.add(raw)
                await self.engine.close()
        elif method == "shopTranslate":
            return await self._job(
                self.market.translate(data, self.engine, self.library.selected, self.prefs), "翻译已停止。"
            )
        elif method == "findModel":
            return await self._job(self.hub.find(plain(data["repo"], "仓库名", 280)))
        elif method == "download":
            ident = plain(data.get("id"), "文件编号", 64)
            self.market.begin(ident)
            response = await self._job(self.hub.download(ident), "下载已暂停，重新选择同一文件可继续。")
            self.market.transfers()
            self.library.add(str(response))
            await self.engine.close()
        elif method == "projector":
            raw = await self.dialog("model", str(self.library.folder)) if not data.get("clear") else ""
            if raw or data.get("clear"):
                self.library.projector(raw)
                await self.engine.close()
        elif method == "select":
            if not any(x["id"] == data["id"] for x in self.library.items):
                raise Problem("找不到此模型。")
            if self.db.get("model") != data["id"]:
                self.db.put("model", data["id"])
                await self.engine.close()
        elif method == "deleteModel":
            await self._job(self.delete_model(data))
        elif method == "remove":
            self.library.remove(data["path"])
            if not self.library.selected or self.engine.loaded != self.library.selected["id"]:
                await self.engine.close()
        elif method == "unload":
            await self.engine.close()
        elif method in ("load", "diagnose"):
            return await self._job(self.load(method == "diagnose"))
        elif method == "prefs":
            next_settings = settings(self.prefs, data)
            if any(next_settings[k] != self.prefs[k] for k in ("threads", "ctx", "modelLimit", "acceleration")):
                await self.engine.close()
            if next_settings["modelLimit"] != self.prefs["modelLimit"]:
                self.hub.limit = self.library.limit = next_settings["modelLimit"]
                self.hub.entries.clear()
                self.library.scan()
            if any(next_settings[k] != self.prefs[k] for k in ("searchMode", "braveSafe")):
                self.research.cache.clear()
            self.prefs_put(next_settings)
        elif method == "registerApp":
            from .platform_desktop import BUILTIN_APPS, launch_target

            path = await self.dialog("exe")
            if path:
                name = plain(Path(path).stem, "应用名称", 96)
                if name in BUILTIN_APPS:
                    raise Problem("此名称已由系统应用使用。")
                record = {"name": name, "path": path}
                launch_target(name, [record])
                self.prefs_put(dict(apps=[x for x in self.prefs["apps"] if x["name"] != name] + [record]))
        elif method == "removeApp":
            self.prefs_put(dict(apps=[x for x in self.prefs["apps"] if x["name"] != data["name"]]))
        elif method == "server":
            server = server_spec(data)
            self.prefs_put(
                dict(servers=[x for x in self.prefs["servers"] if x["name"] != server["name"]] + [server])
            )
        elif method == "removeServer":
            self.prefs_put(dict(servers=[x for x in self.prefs["servers"] if x["name"] != data["name"]]))
        elif method == "testServer":
            return await self._job(mcp_request(server_spec(data)))
        else:
            raise Problem("未知操作。")
        return self.snapshot()
