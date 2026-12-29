"""One turn with explicit permission gates, evidence tracking and small-model recovery."""

from __future__ import annotations

import asyncio
import json
import re
from decimal import Decimal, InvalidOperation
from time import monotonic

from .browser import Browser
from .catalog import CATALOG, WARN
from .common import Problem, clean, clip, encode, now, uid
from .platform_desktop import Desktop, launch, launch_target
from .extensions import mcp_request, shell
from .facts import (
    filter_note,
    group_layout,
    direct_total,
    total_answer,
    group_answer,
    inventory_answer,
    window_titles,
)
from .inference import TooLong
from . import selection
from .pluginschema import arguments_schema
from .planner import FINALS, Plan, decode_action, partial_answer, response_schema
from .workspace import Workspace
from .reading import LocalFiles
from .websearch import WebSearch, public_url, validate_answer, grounded_links, explicit_build
from .routing import previous_request, inferred_paths
from .research import Research


class Refused(Problem):
    pass


def _validate(schema, args):
    # Validators include the JSON Schema specifications and are never needed
    # in a chat-only session. Import and evaluate on a worker thread.
    import jsonschema

    try:
        jsonschema.Draft202012Validator(schema).validate(args)
    except jsonschema.ValidationError as exc:
        raise Problem("参数错误：" + clean(clip(exc.message, 250))) from None


class Runner:
    def __init__(
        self,
        store,
        engine,
        sid,
        model,
        prefs,
        question,
        skills,
        chosen,
        mode,
        selected_window=None,
        system=False,
        research=None,
    ):
        self.store, self.engine, self.sid = store, engine, sid
        self.model, self.prefs = model, prefs
        self.turn = uid()
        self.history = store.history(sid, chars=prefs["ctx"])
        previous = previous_request(store.recent_requests(sid))
        self.plan = Plan(
            question,
            skills,
            chosen,
            mode,
            prefs,
            model.get("vision"),
            previous,
            scoped=bool(selected_window),
            system=system,
        )
        self.ws = Workspace(store.session(sid)["workspace"], store, sid)
        self.live = dict(
            sid=sid,
            turn=self.turn,
            stage="准备任务",
            partial="",
            pending=None,
            step=0,
            started=now(),
            model=model["name"],
            limit=prefs["steps"],
        )
        self.choices = []
        self.attention = None
        self.task = self.reply = None
        self.browser = Browser()
        self.desktop = Desktop(selected_window)
        self.reader = LocalFiles(self.ws.root, self.desktop.stop)
        self.web = WebSearch(
            research or Research(store.home),
            prefs.get("searchMode", "smart"),
            prefs.get("braveSafe", "moderate"),
            lambda stage: self.live.update(stage=stage),
        )
        self.sources = []
        self.passages = []

        self.mcp = self.plan.mcp
        self.grouped_result = None
        self.approved_windows = None
        self.inventory_result = None
        self.total_result = None
        self.signatures = {}
        self.cancelled = self.executing = False

    def log(self, kind, **data):
        if kind == "answer":
            if self.sources:
                data["sources"] = self.sources
                data["text"] = validate_answer(data["text"], self.plan.question, self.passages)
            if self.plan.intent.suggest:
                data["suggest"] = self.plan.intent.suggest
                data["request"] = self.plan.question
            if self.plan.intent.notice:
                data["incomplete"] = True
                data["text"] = self.plan.intent.notice + "\n\n" + data["text"]
        return self.store.log(self.sid, kind, turn=self.turn, **data)

    def cancel(self):
        if self.cancelled:
            return
        self.cancelled = True
        self.desktop.stop.set()
        if self.task and not self.task.done():
            self.live["stage"] = "正在停止"
            # A pre-start task cancelled by asyncio never runs its finally block.
            if self.executing:
                self.task.cancel()

    def decide(self, token, allow):
        if not self.reply or self.reply.done() or token != self.live["pending"]["token"]:
            raise Problem("这条授权请求已过期。")
        self.reply.set_result(allow is True)

    async def approve(self, name, args, preview="", target=None):
        self.reply = asyncio.get_running_loop().create_future()
        label, group, _ = CATALOG[name]
        self.live.update(
            stage="等待确认",
            pending=dict(
                token=uid(),
                name=name,
                label=label,
                args=args,
                warning=(
                    "本轮只会提供这个窗口的标题和编号。其他窗口不在范围内。"
                    if name == "list_windows" and self.desktop.scoped
                    else WARN[group]
                ),
                preview=preview,
                target=target,
            ),
        )
        if self.attention:
            self.attention()
        try:
            allowed = await self.reply
        finally:
            self.live.update(pending=None, stage=label)
            self.reply = None
        if not allowed:
            raise Refused("已拒绝本次操作，任务已停止。此前已完成的更改仍然保留。")
        if self.cancelled:
            raise asyncio.CancelledError

    def verify_summary(self, args):
        """Check an explicit two-row summary against the last computed statistics before asking for approval."""
        q = self.plan.question
        if not re.search(r"第二行|分两行|两行|下行", q):
            return
        if not re.search(r"总计|合计|总和|求和|加总", q):
            return
        raw = next(
            (r for name, _, ok, r, _ in reversed(self.plan.outcomes) if ok and name == "summarize_sheet"), None
        )
        if not raw:
            return
        numeric = json.loads(raw).get("numeric", [])
        selected = [v for v in numeric if v["column"] and v["column"] in q]
        if len(selected or numeric) != 1:
            return
        expected = Decimal((selected or numeric)[0]["sum"])

        def same(cell):
            try:
                return Decimal(str(cell)) == expected
            except InvalidOperation:
                return False

        rows = args["rows"]
        if len(rows) == 1 and len(rows[0]) == 2 and isinstance(rows[0][0], str) and same(rows[0][1]):
            rows = [[rows[0][0]], [rows[0][1]]]
        if len(rows) < 2 or not any(same(v) for v in rows[1]):
            raise Problem(f"表格第二行须包含已核实的总计 {expected}。请把表头和数值分成两行。")
        if len(expected.as_tuple().digits) <= 15:
            for i, v in enumerate(rows[1]):
                if same(v):
                    rows[1][i] = int(expected) if expected == int(expected) else float(expected)
        args["rows"] = rows

    def two_row_total(self):
        """Render an explicitly requested two-row total from unambiguous, verified values."""
        p = self.plan
        if (
            p.pending() != [["write_sheet"]]
            or not p.target.lower().endswith(".xlsx")
            or not re.search("第二行|两行|下行", p.question)
            or not re.search("总计|总和|总额|合计|求和|加总", p.question)
            or re.search(
                "分组|条件|明细|筛选|大于|小于|只统计|另外|平均|最大|最小|分别|多列|按.{1,6}统计|指定|表头为|表头是|表头写",
                p.question,
            )
        ):
            return None
        raw = json.loads(p.outcomes[-1][3])
        columns = raw.get("numeric", [])
        selected = [item for item in columns if item.get("column") and item["column"] in p.question] or columns
        if len(selected) != 1:
            return None
        col = selected[0]
        label = (col.get("column") or "") + "总计"
        return {"path": p.target, "rows": [[label], [col["sum"]]]}

    async def dispatch(self, name, args, meta):
        if not self.plan.permissions.allows(name) or name not in self.plan.options:
            raise Problem("当前权限或任务范围不允许此操作。")
        group = CATALOG[name][1]
        if group == "lookup":
            if self.plan.initial != (name, args):
                raise Problem("仅允许查询用户本次指定的公开搜索词或网址。")
            async with asyncio.timeout(44 if name == "web_search" else 23):
                if name == "web_search":
                    self.live.update(stage="正在检索公开资料")
                    result = await self.web.search(args["query"])
                    if result.get("searches"):
                        meta["summary"] = (
                            ("缓存 · " if result["cached"] else "")
                            + result["searches"][0]["provider"]
                            + f" · 已读 {result['check']['pages']} 页"
                        )
                        if result.get("issues"):
                            meta["summary"] += " · 部分查询失败"
                    if warning := result.get("warning"):
                        self.plan.intent.notice = "\n".join(filter(None, [self.plan.intent.notice, warning]))
                elif name == "read_webpages":
                    result = await self.web.compare(args["urls"])
                    if result["errors"]:
                        self.plan.intent.notice = (
                            f"有 {len(result['errors'])} 个指定网页未能读取，以下仅依据成功获取的页面。"
                        )
                else:
                    page = await self.web.read(args["url"])
                    result = {"results": [dict(page, id=1, provider="指定网页")]}
                self.passages = result["results"]
                self.sources = [
                    {k: r[k] for k in ("id", "title", "url", "provider", "read")}
                    for r in result["results"]
                    if public_url(r["url"])
                ]
                if not self.sources:
                    raise Problem("未能取得可核实的公开来源。")
                return result, None
        if group == "read":
            method = {
                "list_files": self.reader.list,
                "list_locations": self.reader.locations,
                "file_info": self.reader.info,
                "read_bytes": self.reader.raw,
                "find_files": self.reader.find,
                "read_text": self.reader.read,
                "search_text": self.reader.search,
                "read_sheet": self.reader.sheet,
                "summarize_sheet": self.reader.summarize,
                "group_sheet": self.reader.grouped,
            }[name]
            options = {}
            if name in ("summarize_sheet", "group_sheet"):
                # Apply constraints from the user's instruction, even if the model
                # emits a tool call with only the column names.
                instruction, _ = group_layout(self.plan.question)
                for path in (args["path"], self.plan.target):
                    if path:
                        instruction = instruction.replace(path, " ")
                options["instruction"] = instruction
            if name == "summarize_sheet":
                options["evidence"] = direct_total(self.plan)
            result = await asyncio.to_thread(method, **args, **options)
            if name == "summarize_sheet":
                self.total_result = result
            if name == "summarize_sheet" and result.get("issues"):
                names = result["columns"]
                mentioned = {i for i, col in enumerate(names, 1) if col and col in self.plan.question}
                for issue in result["issues"]:
                    if not mentioned or issue["index"] in mentioned:
                        raise Problem(issue["reason"])
            if name == "find_files":
                self.inventory_result = result
            if name == "group_sheet":
                self.grouped_result = result
            return result, None
        if group == "write":
            if name == "write_text" and self.sources and self.passages:
                args["content"] = grounded_links(args["content"], self.passages)
            if (
                name == "write_text"
                and self.sources
                and args["path"].lower().endswith((".md", ".txt"))
                and re.search("附.{0,6}来源|参考|来源|资料|出处|调研|报告", self.plan.question)
                and not re.search("不要.{0,5}(?:网址|链接|来源)|严格|仅包含|只保存", self.plan.question)
            ):
                lines = [
                    f"[{r['id']}] {r['title']}　{r['url']}"
                    for r in self.sources
                    if r["url"] not in args["content"]
                ]
                if lines:
                    args["content"] = args["content"].rstrip() + "\n\n参考来源\n" + "\n".join(lines) + "\n"
            if name == "export_groups":
                if not self.grouped_result:
                    raise Problem("请先完成分组统计。")
                if self.ws.path(args["path"], True) == self.reader.path(self.grouped_result["source"], True):
                    raise Problem("请使用新文件名，避免覆盖数据源。")
                name = "write_sheet"
                rows = self.grouped_result["rows"]
                _, labels = group_layout(self.plan.question)
                if labels:
                    rows = [labels, *rows[1:]]
                args = {"path": args["path"], "rows": rows, "sheet": "分组统计"}
                await asyncio.to_thread(_validate, CATALOG[name][2]["parameters"], args)
            if name == "write_sheet":
                self.verify_summary(args)
            spec, data, original, auto, preview = await asyncio.to_thread(self.ws.prepare, name, args)
            if name == "write_sheet" and self.grouped_result and self.grouped_result.get("filter"):
                preview = filter_note(self.grouped_result) + "\n" + preview
            if not self.prefs.get("autoNew") or not auto or self.plan.retry:
                await self.approve(
                    name, args, preview, {"workspace": str(self.ws.root), "existing": original is not None}
                )
                meta["approved"] = True
            if self.cancelled:
                raise asyncio.CancelledError
            result, undo = self.ws.commit(spec, data, original)
            meta.update(artifact=result["path"], undoId=undo, preview=clip(preview, 4500))
            if not result["verified"]:
                raise Problem("已写入但回读不一致，请手动检查。")
            return result, None
        target = None
        if name == "open_app":
            path = launch_target(args["name"], self.prefs.get("apps", []))
            await self.approve(name, args, target={"程序": path})
            meta["approved"] = True
            return await asyncio.to_thread(launch, args["name"], path, self.ws.root), None
        if name == "list_windows" and self.desktop.scoped:
            target = {"本轮指定窗口": self.desktop.scoped["title"], "PID": self.desktop.scoped["pid"]}
        if group in ("desktop", "vision") and name != "list_windows":
            target = await asyncio.to_thread(self.desktop.identify, args["window"])
        if name == "control_action":
            target = {**target, "控件": (await asyncio.to_thread(self.desktop.control, args))[1]}
        if name == "browser_action":
            target = self.browser.target(args)
        if name == "browser_read":
            target = {"page": self.browser.last["url"]} if self.browser.last else None
        if group == "shell":
            target = {"cwd": str(self.ws.root)}
        if group == "mcp":
            server = next((x for x in self.prefs["servers"] if x["name"] == args["server"]), None)
            if not server:
                raise Problem("MCP 服务不存在。")
            if name == "mcp_call":
                method = self.mcp.get(args["server"], {}).get(args["method"])
                if not method:
                    raise Problem("请先通过 mcp_list 查看该服务的工具。")
                await asyncio.to_thread(_validate, method, args["arguments"])
            target = server
        await self.approve(name, args, target=target)
        meta["approved"] = True
        if group == "shell":
            result = await shell(args["command"], self.ws.root)
            if result["exitCode"] != 0:
                raise Problem(clip(encode(result), 3000))
            return result, None
        if group == "web":
            result = await self.browser.run(name, args)
            if isinstance(result, dict) and result.get("text"):
                url = public_url(result.get("url", ""))
                if url and not any(x["url"] == url for x in self.sources):
                    self.sources.append(
                        dict(
                            id=len(self.sources) + 1,
                            url=url,
                            title=clean(clip(result.get("title") or url, 135)),
                            provider="浏览器",
                            read=True,
                        )
                    )
            return result, None
        if group in ("desktop", "vision"):
            return await asyncio.wait_for(asyncio.to_thread(self.desktop.run, name, args), 20)
        if group == "mcp":
            data = await mcp_request(server, args.get("method"), args.get("arguments"))
            if name == "mcp_list":
                self.mcp[server["name"]] = {
                    x["name"]: arguments_schema(x["schema"]) for x in data if 0 < len(x["name"]) <= 160
                }
            elif data.get("error"):
                raise Problem(data["text"])
            return data, None
        raise Problem("没有该工具。")

    async def act(self, name, args):
        if name not in self.plan.choices() or not self.plan.permissions.allows(name):
            raise Problem("该工具未获启用。")
        label, _, spec = CATALOG[name]
        self.live.update(stage=label, partial="")
        meta = {"approved": False}
        key = (name, json.dumps(args, sort_keys=True, ensure_ascii=False))
        count = self.signatures.get(key, 0)
        self.signatures[key] = count + 1
        start = monotonic()
        error = refused = False
        image = None
        try:
            if count >= 1 and name not in {
                "list_files",
                "read_text",
                "read_sheet",
                "browser_read",
                "inspect_window",
                "list_windows",
                "window_image",
            }:
                raise Problem("相同操作已尝试过，不要重复执行。改用读取或说明障碍。")
            if count >= 3:
                raise Problem("重复调用过多，停止重复。")
            await asyncio.to_thread(_validate, spec["parameters"], args)
            for key, expected in self.plan.bindings().get(name, {}).items():
                choices = expected if isinstance(expected, list) else [expected]
                if args.get(key) not in choices:
                    raise Problem(f"参数 {key} 与任务中待处理的项目不一致。")
            async with asyncio.timeout(1250):
                result, image = await self.dispatch(name, args, meta)
            if name == "list_windows":
                self.approved_windows = result
            output = clean(encode(result))
        except Refused as exc:
            output = str(exc)
            error = refused = True
        except (Problem, ValueError, TypeError, KeyError, OSError, TimeoutError) as exc:
            output = clean(clip(str(exc) or "操作超时", 450))
            error = True
        except Exception as exc:
            output = f"操作未完成（{type(exc).__name__}），请检查文件格式或窗口状态。"
            error = True
        self.log(
            "tool",
            name=name,
            label=label,
            args=clean(encode(args)),
            ok=not error,
            result=clip(
                clean(encode({k: v for k, v in result.items() if k != "results"} | {"sources": self.sources}))
                if name == "web_search" and not error and result.get("searches")
                else output,
                10500,
            ),
            ms=int((monotonic() - start) * 1000),
            **meta,
        )
        if refused:
            raise Refused(output)
        self.plan.record(name, args, not error, output, image)
        if self.plan.failures >= 3 or count >= 3:
            raise Problem("工具连续失败或重复，已停止。请检查执行记录，补充路径或缩小任务后继续。")

    async def predict(self, budget):
        p = self.plan
        use_schema = p.agent and not p.direct_reply
        self.choices = p.choices() if use_schema else []
        schema = (
            response_schema(
                self.choices,
                p.target if not p.batch else "",
                self.desktop.refs,
                p.app_names,
                p.bindings(),
                p.method_schema(),
                header_only=p.grouped and not p.group_headers,
            )
            if use_schema
            else None
        )

        def on_text(raw):
            prefix = partial_answer(raw) if use_schema else raw
            if prefix:
                self.live.update(stage="生成回答", partial=prefix)

        for level in range(budget, 3):
            messages = p.messages(self.history, self.prefs.get("memory", ""), level)
            cap = min(self.prefs["output"], self.prefs["ctx"] // 2)
            if not any(isinstance(m["content"], list) for m in messages):
                tokens = await self.engine.count(messages)
                if tokens:
                    left = self.prefs["ctx"] - tokens - 12
                    if left < min(cap, 500) and level < 2:
                        continue
                    if left < 80:
                        raise TooLong("任务指令过长。请缩短输入或在设置中提高上下文。")
                    cap = min(left, cap)
            try:
                pred = await self.engine.generate(
                    messages,
                    limit=cap,
                    schema=schema,
                    on_text=on_text,
                    temperature=0.12 if p.agent else self.prefs["temperature"],
                )
                self.log(
                    "usage", inputs=pred.inputs, outputs=pred.outputs, speed=pred.speed, elapsed=pred.elapsed
                )
                if level > budget:
                    self.log("note", text="已压缩早期工具输出，保留原任务和近期结果。")
                return pred, level
            except TooLong:
                if level == 2:
                    raise
        raise TooLong("上下文已满。")

    async def choose_guide(self):
        p = self.plan
        options = selection.candidates(p)
        if not options:
            return
        self.live.update(stage="自动匹配技能")
        try:
            item, pred = await selection.select(self.engine, p, options)
        except (Problem, TimeoutError, ValueError):
            return
        self.log("usage", inputs=pred.inputs, outputs=pred.outputs, speed=pred.speed, elapsed=pred.elapsed)
        if item:
            p.selected.append(item)
            p.skill = item
            p.primary = item["id"]
            self.log("skill", name=item["name"], id=item["id"], automatic=True, via="model", mode=p.mode)

    async def loop(self):
        p = self.plan
        self.log(
            "user",
            text=p.original,
            mode=p.mode,
            model=self.model["name"],
            skill=p.primary,
            system=p.permissions.system,
        )
        if self.cancelled:
            raise asyncio.CancelledError
        if p.retry:
            self.log("note", text="按当前权限重试上次任务 · " + clip(p.question, 145))
        for item in p.selected:
            self.log("skill", name=item["name"], id=item["id"], automatic=item["id"] != p.manual, mode=p.mode)
        if p.intent.reply:
            self.log("answer", text=p.intent.reply, incomplete=bool(p.intent.suggest), computed=True)
            return
        if p.writable and p.wants_write:
            try:
                if re.search(
                    r"(?:在|到|至|存入|放入|移入|写入)(?:我的?|本机)?(?:桌面|下载文件夹|下载目录|文档目录|[a-zA-Z]\s*盘)(?:的|根目录|上|下|里)?(?:\s*创建|\s*新建|\s*保存|\s*写入|\s*生成|[，。！？、\s]|$)",
                    p.question,
                ) and not re.search("保存到工作区|另存到工作区|保存为|新建到工作区", p.question):
                    raise Problem(
                        "文件修改仅限当前工作区。请先将目标文件夹选为工作区，或明确指定工作区内的输出文件名。"
                    )
                if p.target:
                    self.ws.path(p.target, True)
                if (
                    p.intent.paths
                    and re.search(r"修改|改成|替换|移动|重命名|改名|编辑", p.question)
                    and not re.search("另存|保存为|写入", p.question)
                ):
                    for path in inferred_paths(p.question, p.target):
                        self.ws.path(path, True)
            except Problem as exc:
                self.log("answer", text=str(exc) + " 本轮没有修改文件。", incomplete=True, computed=True)
                return
        first_step = 1
        if p.initial:
            if p.initial[0] in ("list_files", "read_text") and p.intent.paths and self.reader:
                path = p.initial[1].get("path")
                if path and (path in p.intent.paths):
                    try:
                        actual = await asyncio.to_thread(self.reader.path, path)
                        if actual.is_file() and p.initial[0] == "list_files":
                            p.rebind_initial("read_text", path)
                        elif actual.is_dir() and p.initial[0] == "read_text":
                            p.rebind_initial("list_files", path)
                    except (OSError, Problem):
                        pass
            self.live.update(step=1)
            p.first_guide = p.guidance()
            await self.act(*p.initial)
            if not p.outcomes[-1][2]:
                if p.initial[0] == "web_search" and "密钥" in p.outcomes[-1][3]:
                    p.intent.suggest = "settings"
                self.log("answer", text=p.outcomes[-1][3], incomplete=True, computed=True)
                return
            if p.initial[0] == "list_windows" and p.direct_reply:
                if answer := window_titles(p.question, self.approved_windows):
                    self.log("answer", text=answer, computed=True)
                    return
            if p.initial[0] == "web_search" and p.direct_reply and not p.wants_write and len(p.selected) <= 1:
                # The original has already supplied a single exact, explicitly current build.
                # Bypass generation to avoid retyping errors and unnecessary model load time.
                if exact := explicit_build(p.question, self.passages):
                    self.log("answer", text=f"{exact[0]} [{exact[1]}]", computed=True)
                    return
            if self.inventory_result is not None:
                if answer := inventory_answer(p, self.inventory_result):
                    self.log(
                        "answer", text=answer, computed=True, incomplete=self.inventory_result["truncated"]
                    )
                    return
            first_step = 2
            try:
                todo = p.bind_discovered(self.prefs["steps"] - first_step - int("write_text" in p.options))
            except ValueError as e:
                self.log("answer", text=str(e), computed=True, incomplete=True)
                return
            for arguments in todo:
                if self.cancelled:
                    raise asyncio.CancelledError
                self.live.update(step=first_step)
                await self.act("read_text", arguments)
                first_step += 1
                if not p.outcomes[-1][2]:
                    self.log("answer", text=p.outcomes[-1][3], incomplete=True, computed=True)
                    return
        model_ready = False
        budget = repairs = 0
        for step in range(first_step, self.prefs["steps"] + 1):
            if self.cancelled:
                raise asyncio.CancelledError
            resolved = p.resolved_step() if not model_ready else None
            if resolved:
                name, args = resolved
                if name == "move_file" and p.files and len(p.files.remaining) > self.prefs["steps"] - step + 1:
                    raise Problem("剩余步骤不足以移动全部指定文件。请拆分任务或调高步骤上限。")
                if name == "move_file" and p.files and not p.files.done:
                    await asyncio.to_thread(
                        self.ws.check_moves, [p.files.arguments(path) for path in p.files.remaining]
                    )
                self.live.update(step=step, partial="")
            else:
                if not model_ready:
                    self.live.update(stage="加载本地模型")
                    await self.engine.load(self.model, self.prefs)
                    await self.choose_guide()
                    model_ready = True
                self.live.update(stage="选择下一步" if p.agent else "处理问题", step=step, partial="")
                pred, budget = await self.predict(budget)
                if not p.agent or p.direct_reply:
                    self.log("answer", text=clean(pred.text.strip()), truncated=pred.truncated)
                    return
                try:
                    if pred.truncated:
                        raise ValueError("输出过长")
                    name, args = decode_action(pred.text, self.choices)
                except (ValueError, TypeError):
                    if repairs or pred.truncated:
                        raise Problem("指令过长或不完整，已阻止执行。请拆分任务或增大输出上限。") from None
                    repairs += 1
                    self.log("note", text="检测到不完整的指令，正在重新生成。")
                    p.record("format", {}, False, "请按规定格式仅输出单步 JSON。")
                    continue
            if name in FINALS:
                needs = p.pending()
                if needs or name == "ask_user":
                    self.log("note", text="还没有足够的执行证据，任务未完成。")
                self.log("answer", text=clean(args["answer"]), incomplete=bool(needs) or name == "ask_user")
                return
            await self.act(name, args)
            if resolved and not p.outcomes[-1][2]:
                self.log("answer", text=p.outcomes[-1][3], incomplete=True, computed=True)
                return
            if p.direct_reply and name == "write_text":
                result = json.loads(p.outcomes[-1][3])
                reply = f"已保存到工作区的 `{result['path']}`，并已回读核验。"
                if re.search("同时告诉我|也告诉我|并告诉我|回复中|展示|给我看看", p.question):
                    reply += "\n\n" + clip(clean(args["content"]), 1800)
                self.log("answer", text=reply, computed=True)
                return
            if (
                name == "summarize_sheet"
                and p.outcomes[-1][2]
                and (output := self.two_row_total())
                and step < self.prefs["steps"]
            ):
                self.live.update(step=step + 1)
                await self.act("write_sheet", output)
                if p.outcomes[-1][2]:
                    self.log(
                        "answer",
                        text=f"已保存并回读核验 {p.target}。{output['rows'][0][0]}为 {output['rows'][1][0]}。",
                        computed=True,
                    )
                else:
                    self.log("answer", text=p.outcomes[-1][3], incomplete=True)
                return
            if not p.pending() and p.outcomes[-1][2]:
                computed = ""
                if name == "move_file" and resolved:
                    moved = [
                        json.loads(raw)["path"]
                        for tool, _, ok, raw, _ in p.outcomes
                        if tool == "move_file" and ok
                    ]
                    computed = (
                        f"已移动并核对 {len(moved)} 个文件。"
                        + "\n\n"
                        + "\n".join("- " + path for path in moved)
                    )
                elif name == "summarize_sheet" and self.total_result:
                    computed = total_answer(p, self.total_result)
                elif (
                    name == "group_sheet"
                    and resolved
                    and self.grouped_result
                    and not p.target
                    and not p.group_export
                    and self.grouped_result["groups"] <= 12
                ):
                    computed = group_answer(self.grouped_result, "")
                elif (
                    name == "export_groups"
                    and self.grouped_result
                    and not re.search("建议|解读|原因|解释|趋势|异常|比较|分析|另外|然后|再把|接着", p.question)
                ):
                    computed = group_answer(self.grouped_result, args["path"])
                if computed:
                    self.log("answer", text=computed, computed=True)
                    return
            missing = next(
                (
                    x[1].get("path")
                    for x in p.outcomes
                    if x[0] in {"read_text", "read_sheet", "summarize_sheet"}
                    and not x[2]
                    and ("找不到" in x[3] or "不存在" in x[3])
                ),
                None,
            )
            if missing and p.fixed.get(name, {}).get("path") == missing:
                self.log("answer", text=p.outcomes[-1][3], incomplete=True, computed=True)
                return
            if (
                missing
                and missing in p.question
                and any(
                    k == "list_files" and a.get("path", ".") in (".", "./") and ok and '"items":[]' in result
                    for k, a, ok, result, _ in p.outcomes
                )
            ):
                self.log(
                    "answer",
                    text=f"在当前工作区找不到 {missing}，可见的文件清单为空。请检查工作区或文件名。",
                    incomplete=True,
                )
                return
        raise Problem("达到任务步数上限，已暂停执行。可查看结果后下达下一条指令。")

    async def run(self):
        self.executing = True
        try:
            await self.loop()
        except asyncio.CancelledError:
            self.log("stop", text="任务已停止。已完成的文件操作可单独撤销。")
        except Refused as exc:
            self.log("stop", text=str(exc))
        except (Problem, OSError) as exc:
            self.log("error", text=clean(clip(str(exc), 500)))
        except Exception as exc:
            self.log("error", text=f"执行中断（{type(exc).__name__}）。请检查模型与工作区。")
        finally:
            self.executing = False
            self.desktop.stop.set()
            self.live.update(stage="释放任务资源", pending=None, partial="")
            try:
                await asyncio.wait_for(self.browser.close(), 6)
            except Exception:
                pass
            self.engine.last_use = monotonic()
