"""Offline benchmark for the history bridge, model discovery and spreadsheet export.

Run inside the source tree with the locked dependencies installed. The optional
models directory is read only. The benchmark never opens the user's history.
"""

from __future__ import annotations

import argparse
import gc
import json
from pathlib import Path
import statistics
import sys
import tempfile
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from harness import __version__
from harness.common import encode
from harness.models import Library, inspect_model
from harness.store import Store
from harness.workspace import Workspace


def measure(func, runs, *, payload=False):
    times = []
    for _ in range(runs):
        gc.collect()
        start = perf_counter()
        result = func()
        times.append(round((perf_counter() - start) * 1000, 3))
    sample = {"median_ms": statistics.median(times), "runs_ms": times}
    if payload:
        sample["bytes"] = len(result.encode("utf-8"))
    return sample


def run(args, root, db):
    work = root / "Workspace"
    work.mkdir()
    report = dict(version=__version__, sessions=args.sessions, turns=args.turns)
    if args.models:
        files = [
            p
            for p in sorted(args.models.glob("*.gguf", case_sensitive=False))
            if not p.name.lower().startswith("mmproj")
        ]
        if not files:
            raise SystemExit("未找到可测试的 GGUF 主模型。")
        library = Library(db, args.models)
        if library.errors:
            raise SystemExit("请使用有效的单文件 GGUF 测试目录。默认参数规模上限为 4B。")
        report["files"] = len(files)
        report["inspect"] = measure(lambda: [inspect_model(x) for x in files], args.runs)
        report["rescan"] = measure(library.scan, args.runs)
    with db.db:
        db.db.execute("BEGIN")
        for i in range(args.sessions):
            sid = db.create(f"研究城市与天气 {i}", "D:/Workspace")
            db.log(sid, "user", text=f"帮我研究城市与天气 {i}")
            db.log(sid, "answer", text="这是一个普通的回答。" * 18 + str(i))
        for i in range(args.turns):
            db.log(sid, "user", text=f"分析销售报表 {i}")
            db.log(
                sid,
                "tool",
                name="read_text",
                result=dict(content="国内销量较同期增长五成\n" * 540),
                artifact=f"汇总-{i}.txt",
            )
            db.log(sid, "answer", text="调查数据，请查看。\n" * 30)
    report["events"] = 2 + args.turns * 3
    report["sidebar"] = measure(lambda: encode(db.session_page()["items"]), args.runs, payload=True)
    report["open"] = measure(lambda: encode(db.event_page(sid)["items"]), args.runs, payload=True)
    report["history"] = measure(lambda: db.history(sid, 4096), args.runs)
    report["search_miss"] = measure(lambda: db.search_page("增长不存在", None), args.runs)
    report["search_hit"] = measure(lambda: db.search_page("普通的回答", None), args.runs)
    ws = Workspace(work, db, sid)
    rows = [[f"金额{i}" for i in range(24)]] + [[j * 500 + i for i in range(24)] for j in range(499)]
    spec = {"path": "报表.xlsx", "rows": rows}
    ws.prepare("write_sheet", spec)
    report["sheet_500x24"] = measure(lambda: ws.prepare("write_sheet", spec), args.runs)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sessions", type=int, default=5000)
    parser.add_argument("--turns", type=int, default=500)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--models", type=Path)
    args = parser.parse_args()
    if min(args.sessions, args.turns, args.runs) < 1:
        parser.error("计数必须大于 0。")
    if args.models:
        args.models = args.models.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="agentharness-bench-") as folder:
        root = Path(folder)
        db = Store(root / "data")
        try:
            print(json.dumps(run(args, root, db), indent=2))
        finally:
            db.close()


if __name__ == "__main__":
    main()
