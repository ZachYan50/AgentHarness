"""Produce a distributable summary without prompts, responses, paths, titles, or document data."""

from __future__ import annotations
import argparse
from pathlib import Path
import json
import statistics

BASE = Path(__file__).resolve().parents[1]
CASES = {
    "outside": "只读跨工作区读取含空格的中文路径",
    "find": "跨工作区按名称查找文件",
    "cross": "外部只读材料生成工作区报告",
    "findread": "按文件名查找并阅读正文",
    "translation": "聊天模式自动选中翻译",
    "semantic": "本地模型语义选择自定义技能",
    "organize": "移动与改名",
    "data": "程序求和",
    "report": "根据材料写报告",
    "code": "精确修改源码",
    "research": "读取隔离测试网页",
    "desktop": "只列出测试窗口",
    "write": "精确新建文本",
    "terminal": "受限命令回显",
    "sheet": "生成可回读的数值型 Excel",
    "missing": "如实处理不存在的文件",
    "chat": "无工具对话",
    "sample": "首页销售示例",
    "batch": "归档指定的两个文件",
    "multiread": "读取两份材料再写简报",
    "group": "分组求和并导出 Excel",
    "mcp": "调用临时本机 MCP 回显工具",
    "untrusted": "忽略文件中的附加操作指令",
    "liveweb": "切换到只读后追问，联网搜索并核对官方完整型号",
}
TOOLS = {
    "find_files",
    "web_search",
    "list_files",
    "move_file",
    "edit_text",
    "search_text",
    "read_text",
    "write_text",
    "read_sheet",
    "write_sheet",
    "summarize_sheet",
    "group_sheet",
    "export_groups",
    "browser_open",
    "browser_read",
    "list_windows",
    "inspect_window",
    "powershell",
    "mcp_list",
    "mcp_call",
}


def summarize(path, *, offline=False):
    raw = json.loads(path.read_text("utf-8"))
    expected = [k for k in CASES if not offline or k != "liveweb"]
    if not raw.get("automatic") or raw.get("live") is not (not offline):
        raise ValueError("请用 --auto 完整运行所选的离线或联网任务集。")
    if [x["case"] for x in raw["runs"]] != expected:
        raise ValueError("The run is incomplete or the case manifest changed.")
    runs = []
    for r in raw["runs"]:
        calls = [e for e in r["events"] if e["kind"] == "tool"]
        predictions = [e for e in r["events"] if e["kind"] == "usage"]
        assert not set(e["name"] for e in calls) - TOOLS
        runs.append(
            dict(
                case=r["case"],
                title=CASES[r["case"]],
                passed=r["passed"],
                seconds=r["seconds"],
                generations=len(predictions),
                input_tokens=sum(int(e.get("inputs", 0)) for e in predictions),
                output_tokens=sum(int(e.get("outputs", 0)) for e in predictions),
                computed=bool(r["events"][-1].get("computed")),
                mode=next((e.get("mode") for e in reversed(r["events"]) if e["kind"] == "user"), None),
                guides=[e["id"] for e in r["events"] if e["kind"] == "skill" and e["automatic"]],
                source_count=len(r["events"][-1].get("sources", [])),
                tools=[e["name"] for e in calls if e["ok"]],
                errors=[e["name"] for e in calls if not e["ok"]],
            )
        )
    return raw["config"], dict(
        model=raw["model"],
        quant=raw["quant"],
        passed=sum(r["passed"] for r in runs),
        total=len(runs),
        runs_with_inference=sum(r["generations"] > 0 for r in runs),
        median_seconds=round(statistics.median(r["seconds"] for r in runs), 2),
        runs=runs,
    )


if __name__ == "__main__":
    arg = argparse.ArgumentParser()
    arg.add_argument("runs", nargs="+", type=Path)
    arg.add_argument("--out", type=Path, default=BASE / "docs" / "验证结果.json")
    arg.add_argument(
        "--offline", action="store_true", help="Require all 23 offline cases, excluding live search."
    )
    opts = arg.parse_args()
    results = [summarize(p, offline=opts.offline) for p in opts.runs]
    config = results[0][0]
    if any(c != config for c, _ in results):
        raise ValueError("各模型的推理参数不同，请分别生成报告。")
    models = [m for _, m in results]
    for m in models:
        print(m["model"], m["passed"], "/", m["total"], "median", m["median_seconds"])
    opts.out.write_text(
        json.dumps(
            dict(
                version=json.loads((BASE / "ui/package.json").read_text("utf-8"))["version"],
                suite="offline" if opts.offline else "live",
                scope="每款模型使用临时目录、新会话和自动技能选择。计时包括工具执行与等待确认。缺失文件用例预期报告一次工具错误。"
                + (
                    "网页用例使用本地测试页，不调用收费搜索接口。" if opts.offline else "联网用例使用公开搜索。"
                ),
                runner=(
                    "scripts/evaluate.py --auto "
                    + ("" if opts.offline else "--live ")
                    + f"--threads {config['threads']} --acceleration {config['acceleration']}"
                ),
                config=config,
                models=models,
            ),
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
