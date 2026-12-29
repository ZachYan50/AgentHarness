"""Render unambiguous spreadsheet answers from actual computed evidence."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, localcontext
import re

from .common import clip, clean
from .criteria import for_binding


def direct_total(plan, question=None):
    """Only use the total renderer for simple requests for a number or its calculation."""
    q = plan.question if question is None else question
    if (
        plan.grouped
        or plan.target
        or plan.restricted
        or not plan.source_sheet
        or plan.primary not in ("", "data")
        or not re.search(r"合计|求和|总计|总额|总和", q)
    ):
        return False
    return not re.search(
        r"按|其中|满足|筛选|过滤|大于|小于|高于|低于|超过|不少于|仅统计|只统计|不含|排除|去重|不计|除了|如果|仅算|每|平均|均值|最大|最小|最高|最低|前\d|后\d|比率|占比|差额|哪些|分别|结论|趋势|异常|分析|比较|对比|建议|解释|保留.{0,4}位|四舍五入|折算|换算|人民币|美元|分组|分项|清单|可视化|图表|执行|网页|部门|区域|不同|另存|导出|代码|JSON|[<>＝=]",
        q,
        re.I,
    )


def safe(value):
    return clean(clip(str(value), 160)).replace(chr(96), "").replace("\n", " ")


def filter_note(result):
    f = result["filter"]
    return (
        f"筛选「{safe(f['column'])}{f['operator']}{safe(f['value'])}」，"
        f"共 {f['total']} 行，符合条件的有 {f['matched']} 行。"
    )


def total_answer(plan, result):
    question = plan.question
    if result.get("filter"):
        question = for_binding(question, result["columns"])
    if not direct_total(plan, question) or result.get("source") != plan.source_sheet:
        return ""
    numeric = result["numeric"]
    selected = [v for v in numeric if v["column"] and v["column"] in question]
    if (not selected and result.get("issues")) or len(selected or numeric) != 1:
        return ""
    stats = (selected or numeric)[0]
    if not stats["column"] or result["columns"].count(stats["column"]) != 1:
        return ""
    # A customer name or a category can imply a filter even without a word like "筛选".
    # Never certify a whole-column result if the request has unexplained qualifiers.
    rest = question.replace(plan.source_sheet, "").replace(str(stats["column"]), "")
    rest = re.sub(r"""[\s，。、,.:：；;！？!?“”‘’「」《》"'()（）\x60]""", "", rest)
    rest = re.sub(
        r"不要写文件|不用写文件|不写文件|不要保存|无需保存|不落盘|用程序|调用工具|通过程序|使用程序|"
        r"工作区文件|工作区|文件中|工作表|表格|数据|全部|所有|总共|整列|全列|"
        r"请|帮我|计算过程|计算|求出|统计|求和|总计|合计值|合计|总和|总额|加总|"
        r"回答|告诉我|给出|列出|返回|输出|结果|数值|数字|算式|依据|是多少|多少|值|"
        r"这份|这个|里面|其中的|中的|里的|所有行|从|把|将|的|中|里|并|只|仅|和",
        "",
        rest,
    )
    if rest:
        return ""
    terms = stats.get("terms", [])
    value = stats["sum"]
    missing = stats["empty"] + stats["other"]
    if not missing and re.search(r"(?:只|仅)(?:回答|输出|返回)(?:合计值|数字|结果|总额|总计|数值)", question):
        return value
    col = safe(stats["column"])
    src = safe(result["source"])
    text = (
        f"**{col}合计为 {value}**\n\n根据 {chr(96)}{src}{chr(96)} 的「{col}」列，共 {stats['count']} 个数值。"
    )
    if result.get("filter"):
        text += " " + filter_note(result)
    if missing:
        text += f" 已跳过 {stats['empty']} 个空值和 {stats['other']} 个非数值。"
    if terms and len(terms) == stats["count"]:
        try:
            with localcontext() as ctx:
                ctx.prec = 220
                if sum(Decimal(n) for n in terms) == Decimal(value):
                    eq = " + ".join(f"({n})" if n.startswith("-") else n for n in terms)
                    text += "\n\n" + chr(96) + f"{eq} = {value}" + chr(96)
        except InvalidOperation:
            pass
    return text


_LAYOUT = re.compile(
    r"""[，,；;。]\s*第[一1]列(?:的?列名|标题)?(?:为|是|叫|写)?\s*[“「\x60]?([\w%（）()/-]{1,28})[”」\x60]?\s*[,，、；;]\s*"""
    r"""第[二2]列(?:的?列名|标题)?(?:为|是|叫|写)?\s*[“「\x60]?([\w%（）()/-]{1,28})[”」\x60]?[。.！!]*\s*$"""
)


def group_layout(question):
    # Only accept an explicit pair, so that the values and their order stay fixed.
    match = _LAYOUT.search(question)
    if not match or match[1] == match[2]:
        return question, None
    return question[: match.start()], list(match.groups())


def plain_group_request(plan, fields):
    """Do not silently discard a filter or second operation when bypassing inference."""
    if not all(isinstance(fields.get(k), str) and fields[k] for k in ("by", "value", "operation")):
        return False
    by, metric = fields["by"], fields["value"]
    if by == metric or any(plan.group_headers.count(k) != 1 for k in (by, metric)):
        return False
    question, labels = group_layout(plan.question)
    question = for_binding(question, plan.group_headers)
    if labels and not plan.group_export:
        return False
    for path in (plan.source_sheet, plan.target):
        if path:
            question = question.replace(path, "")
    for column in sorted((by, metric), key=len, reverse=True):
        if column not in question:
            return False
        question = question.replace(column, "")
    operation = {
        "sum": "合计|总额|总计|总和|求和|加总",
        "mean": "平均值|平均数|平均|均值",
        "min": "最小值|最低值|最小|最低",
        "max": "最大值|最高值|最大|最高",
        "count": "非空数量|计数|条数|笔数",
    }.get(fields["operation"])
    if not operation or not re.search(operation, question):
        return False
    question = re.sub(operation, "", question)
    if plan.group_export:
        question = re.sub(
            r"另存[为到]?|保存到|保存为|写入到|写入|导出[到为至]|输出到|保存|导出|新建|生成|工作簿|文件名|Excel",
            "",
            question,
            flags=re.I,
        )
    question = re.sub(r"""[\s，。、,.:：；;！？!?“”‘’「」《》"'()（）\x60]""", "", question)
    question = re.sub(
        r"请帮我|麻烦|帮我|请|工作区|文件|读取|处理|所有行|全部|表格|这份|数据|按照|根据|以|作为|"
        r"分组|各组|每个|每组|分别|汇总|统计|计算|求出|结果|展示|列出|给出|告诉我|输出|是多少|多少|"
        r"把|将|按|的|中|里|并|为|到|再|和",
        "",
        question,
    )
    return not question


def group_answer(group, path):
    """Echo only verified cells, including how many rows were omitted from aggregation."""
    header = group["rows"][0]
    title = f"已按「{safe(header[0])}」汇总，共 {group['groups']} 组。"
    if path:
        title += " 结果已保存到 " + chr(96) + safe(path) + chr(96) + "。"
    if group.get("filter"):
        title += " " + filter_note(group)
    if group["skipped"]:
        title += f" 已跳过 {group['skipped']} 行空白或缺少统计值的记录。"
    if 0 < group["groups"] <= 12:
        title += f"\n\n{safe(header[1])}\n\n" + "\n".join(
            f"- {safe(k)}　{safe(v)}" for k, v in group["rows"][1:]
        )
    return title


def inventory_answer(plan, result):
    """Report bounded scans without asking a language model to count or sort truncated lists."""
    if not plan.initial or plan.initial[0] != "find_files" or plan.follow_files or plan.wants_write:
        return ""
    args = plan.initial[1]
    order = args.get("order")
    count = args.get("count")
    if not (order or count or args.get("kind") or args["query"].startswith("*.")):
        return ""
    if re.search(
        r"分析|建议|归纳|阅读|提取|打开|对比|总结|整理|清理|分类|读取|导出|统计.{0,8}(总大小|总容量|占用)",
        plan.question,
    ):
        return ""
    scope = result["scope"]
    scope = {"*": "本机各磁盘", ".": "当前工作区"}.get(scope, scope)
    label = {
        "file": "文件",
        "directory": "文件夹",
        "word": "Word 文档",
        "excel": "Excel 工作簿",
        "slides": "演示文稿",
        "image": "图片",
        "audio": "音频文件",
        "video": "视频文件",
        "archive": "压缩包",
        "text": "文本文件",
    }.get(args.get("kind"), "文件")
    if args["query"].startswith("*."):
        label = args["query"][2:].upper() + " 文件"
    items = result["items"]
    n = result["matched"]
    short = result["truncated"]
    here = "含子目录" if result["recursive"] else "仅当前层"
    brief = f"已在 {scope}（{here}）中找到 {n} 个{label}。"
    if short:
        brief += "本次扫描未覆盖全部目录，数量和排序仅适用于已扫描的范围。可以指定更小的文件夹重试。"
    if result["skipped"]:
        brief += f"有 {result['skipped']} 个无法访问的项目已跳过。"
    if not n or (count and not order and not re.search("列出|路径|文件名|清单|展示|分别|哪些", plan.question)):
        return brief
    lines = []
    if order:
        brief += "以下按文件大小从大到小排列。" if order == "largest" else "以下按修改时间从新到旧排列。"
    for row in items[:20]:
        name = row["path"].replace(chr(96), "")
        if order == "newest":
            extra = "　" + row["modified"].replace("T", " ")
        elif order == "largest":
            size = row["bytes"]
            unit, divisor = next(
                (s, d)
                for s, d in (("GiB", 2**30), ("MiB", 2**20), ("KiB", 2**10), ("字节", 1))
                if size >= d or d == 1
            )
            extra = f"　{size / divisor:.2f} {unit}" if divisor > 1 else f"　{size} 字节"
        else:
            extra = ""
        lines.append(f"- {chr(96)}{name}{chr(96)}{extra}")
    if len(items) > 20:
        lines.append("这里只列出前 20 条。更多条目可展开查找记录查看。")
    return clean(brief + "\n\n" + "\n".join(lines))


def window_titles(question, records):
    """Render an approved snapshot literally for simple title, count and substring requests."""
    if not isinstance(records, list) or re.search(
        r"分析|判断|总结|解释|翻译|推荐|区分|比较|背景|描述|分类|整理|应该|为什么|是什么程序|分别做什么|有什么用|前台|正在使用|当前活动|哪个程序|不包含|不带|排除|开头|结尾",
        question,
    ):
        return ""
    query = re.search(
        r"""(?:标题|名称|名字)(?:之?中|里|内|里面)?(?:包含|含有|带有|带|含|是|为|叫)\s*(?:[“「《"'\x60]([^」”》"'\x60\n]+)[」”》"'\x60]|([^，,。；;！？\n]+?)(?=\s*(?:的|这(?:个|两|三|几)|窗口|[，,。；;！？?]|$)))""",
        question,
        re.I,
    )
    needle = (query[1] or query[2]).strip() if query else ""
    if not query and re.search(r"包含|带有|含有|以.+开头|找出|筛选|相关|有没有|是否|哪个|匹配|有关", question):
        return ""
    rows = []
    for record in records:
        title = str(record.get("title", ""))
        if not title or (needle and needle.casefold() not in title.casefold()):
            continue
        label = clean(title).replace("\n", " ").replace("\r", " ")
        if re.search(r"pid|进程号|进程编号", question, re.I):
            label += "　PID " + str(record.get("pid", ""))
        if re.search(r"句柄|窗口编号|窗口号", question):
            label += "　窗口编号 " + str(record.get("window", ""))
        rows.append(label)
    truncated = len(records) >= 70
    if not rows:
        result = "已读取的窗口标题里没有匹配项。" if needle else "没有读取到可见的应用窗口。"
    elif len(rows) == 1 and not re.search("多少|几个|数量|总数", question):
        result = rows[0]
    else:
        result = f"本次读取到 {len(rows)} 个" + ("符合条件的" if needle else "可见的") + "窗口。"
        if not re.search("只(?:告诉我|说|给|回答|显示|要)(?:数量|总数|数字|个数)", question):
            result += "\n\n" + "\n".join("- " + row for row in rows)
    if truncated:
        result += "\n\n已达到 70 个窗口的读取上限，结果可能不完整。"
    return result
