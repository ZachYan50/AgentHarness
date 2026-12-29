"""Test the local model on one synthetic, PID-checked Win32 window. No global mouse or keyboard input."""

import asyncio
import json
from pathlib import Path
import sys
import tempfile
import time

import win32gui
import win32process

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness.agent import Runner
from harness.desktop import Desktop
from harness.inference import Engine
from harness.models import inspect_model
from harness.service import DEFAULTS
from harness.store import Store
from harness.extensions import skills


ROOT = Path(__file__).resolve().parents[1]


class Fixture(Desktop):
    def __init__(self, info):
        super().__init__(info)
        self.info = info

    def windows(self):
        ref = self.info["window"]
        if (
            win32gui.GetWindowText(int(ref)) != self.info["title"]
            or win32process.GetWindowThreadProcessId(int(ref))[1] != self.info["pid"]
        ):
            raise RuntimeError("Fixture changed")
        if not self.scoped:
            raise RuntimeError("Scope missing")
        return super().windows()

    def run(self, name, args):
        if name not in ("list_windows", "inspect_window", "control_action"):
            raise ValueError("Unexpected desktop request")
        return super().run(name, args)


async def go():
    model = await asyncio.to_thread(lambda: inspect_model(Path(sys.argv[1]).resolve()))
    engine = Engine()
    owner = await asyncio.create_subprocess_exec(
        sys.executable, str(ROOT / "tests" / "window_fixture.py"), stdout=asyncio.subprocess.PIPE
    )
    info = None
    try:
        info = json.loads(await asyncio.wait_for(owner.stdout.readline(), 10))
        with tempfile.TemporaryDirectory(prefix="ah_control_") as tmp:
            folder = Path(tmp)
            store = Store(folder / "data")
            work = folder / "files"
            work.mkdir()
            task = "在普通输入框里填入「春天」。只用控件操作，不要用鼠标或命令。填写成功就结束。"
            r = Runner(
                store,
                engine,
                store.create("control", work),
                model,
                {**DEFAULTS, "groups": ["desktop"], "steps": 6},
                task,
                {s["id"]: s for s in skills(store.home)},
                "",
                "write",
                selected_window=info,
            )
            r.desktop = Fixture(info)
            r.task = asyncio.create_task(r.run())
            started = time.monotonic()
            ok = False
            while not r.task.done():
                await asyncio.sleep(0.15)
                if time.monotonic() - started > 260:
                    r.cancel()
                    break
                if req := r.live["pending"]:
                    args = req["args"]
                    allow = (
                        req["name"] == "list_windows"
                        or args.get("window") == info["window"]
                        and (
                            req["name"] == "inspect_window"
                            or req["name"] == "control_action"
                            and args.get("action") == "fill"
                            and args.get("text") == "春天"
                            and req["target"]["控件"]["type"] == "EditControl"
                        )
                    )
                    print(req["name"], args, allow, flush=True)
                    r.decide(req["token"], allow)
            await r.task
            events = store.events(r.sid)
            for event in events:
                if event["kind"] == "tool" and event["name"] == "control_action" and event["ok"]:
                    ok = json.loads(event["result"])["verified"]
            print(events[-1]["kind"], events[-1].get("text", ""), "verified", ok)
            store.close()
            return 0 if ok else 1
    finally:
        await engine.close()
        if info and win32gui.GetWindowText(int(info["window"])) == info["title"]:
            win32gui.PostMessage(int(info["window"]), 16, 0, 0)
        if owner.returncode is None:
            try:
                await asyncio.wait_for(owner.wait(), 2)
            except TimeoutError:
                owner.terminate()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(go()))
