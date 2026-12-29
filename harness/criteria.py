"""Resolve one explicit comparison against the actual header before aggregating."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import operator
import re

from .common import Problem

_ALIASES = {
    "大于等于": ">=",
    "不低于": ">=",
    "不少于": ">=",
    "不小于": ">=",
    "≥": ">=",
    "小于等于": "<=",
    "不高于": "<=",
    "不超过": "<=",
    "不大于": "<=",
    "≤": "<=",
    "不等于": "!=",
    "≠": "!=",
    "等于": "=",
    "==": "=",
    "＝": "=",
    "大于": ">",
    "高于": ">",
    "超过": ">",
    "小于": "<",
    "低于": "<",
}
_COMPARE = {">": operator.gt, "<": operator.lt, ">=": operator.ge, "<=": operator.le}
_OPERATORS = sorted({*_ALIASES, *_COMPARE, "=", "!="}, key=len, reverse=True)
_COMPARISON = "|".join(re.escape(v) for v in _OPERATORS)
_SIGNAL = re.compile(_COMPARISON + r"|筛选|过滤出|只保留|仅保留|满足条件|排除|去掉")
_LEAD = r"(?:只统计|仅统计|只计算|仅计算|只汇总|仅汇总|筛选出?|过滤出|只保留|仅保留|其中|满足)"
_UNSUPPORTED = "没有执行整表统计。请明确一项筛选条件，例如「类别=A」或「金额>=100」，多条件请先在表格中筛选。"


def _number(raw):
    try:
        if not raw or len(raw) > 120 or "_" in raw:
            raise InvalidOperation
        value = Decimal(raw)
        if not value.is_finite() or abs(value.adjusted()) >= 40:
            raise InvalidOperation
        return value
    except InvalidOperation:
        raise Problem("数值筛选需要纯数字，请检查单位和格式。") from None


@dataclass(frozen=True)
class Criterion:
    column: str
    op: str
    value: str
    remaining: str


def parse_condition(question, headers):
    """Parse only an explicit comparison. Never guess a value from a data row."""
    if not question or not (_SIGNAL.search(question) or re.search(_LEAD, question)):
        return None
    columns = sorted({k.strip() for k in headers if k.strip()}, key=len, reverse=True)
    if not columns:
        raise Problem(_UNSUPPORTED)
    fields = "|".join(re.escape(k) for k in columns)
    # Avoid treating a question such as '合计是多少' as an equality.
    pattern = re.compile(
        rf"(?P<lead>{_LEAD})?\s{{0,12}}[「“\x60]?(?P<field>{fields})[」”\x60]?\s*"
        rf"(?P<op>{_COMPARISON}|为)\s*"
        r"""(?:「([^」]+)」|“([^”]+)”|"([^"]+)"|'([^']+)'|([\w.+-]+?))"""
        r"(?=的|[，,。;；、\s！!？?]|$)"
    )
    match = pattern.search(question)
    if not match or match["op"] == "为" and not match["lead"]:
        if _SIGNAL.search(question):
            raise Problem(_UNSUPPORTED)
        if lead := re.search(_LEAD + r"([^，。；,;\n]+)", question):
            rest = lead[1]
            for column in columns:
                rest = rest.replace(column, "")
            rest = re.sub(
                r"合计|总额|总计|总和|求和|平均值?|均值|数量|笔数|的|列|所有|全部|[「」“”\s]", "", rest
            )
            if rest:
                raise Problem(_UNSUPPORTED)
        return None
    before = question[: match.start()]
    after = question[match.end() :]
    if (
        before
        and before[-1].isascii()
        and before[-1].isalnum()
        or re.search(r"(?:不要|不含|不|非|除去|或者|或|并且|排除|除)$", before.rstrip())
        or re.match(r"\s*(?:或|和|且|及|、|以及|到\s*\d|至\s*\d)", after)
        or _SIGNAL.search(before + after)
        or re.search(rf"(?:{fields})\s*为[^，,。;；\s]", before + after)
        or re.match(r"[，,；;]\s*(?:且|并且|或|仅统计|只统计|满足|筛选)", after)
    ):
        raise Problem(_UNSUPPORTED)
    field = match["field"]
    if sum(h.strip() == field for h in headers) != 1:
        raise Problem("筛选字段必须有唯一列名。")
    op = _ALIASES.get(match["op"], match["op"])
    value = next(v for v in match.groups()[3:] if v is not None).strip()
    if not value or len(value) > 120 or (match[8] is not None and re.search("或者|并且|以及|或|且", value)):
        raise Problem(_UNSUPPORTED)
    after = re.sub(r"^\s*的?(?:记录|数据行|行数据|数据|行)(?=[\s，,。；;]|$)", "", after)
    return Criterion(field, "=" if op == "为" else op, value, before + " " + after)


def for_binding(question, headers):
    """Only use the residual wording for column selection, never for permission checks."""
    try:
        criterion = parse_condition(question, headers)
    except Problem:
        return question
    return criterion.remaining if criterion else question


def select_rows(source, question):
    rows = source["rows"]
    if not question or not rows:
        return rows, None
    headers = [k.strip() for k in rows[0]]
    criterion = parse_condition(question, headers)
    if not criterion:
        return rows, None
    i = headers.index(criterion.column)
    for issue in source.get("issues", []):
        if issue["index"] == i + 1:
            raise Problem(issue["reason"])
    numeric = _COMPARE.get(criterion.op)
    target = _number(criterion.value) if numeric else criterion.value
    selected = [rows[0]]
    for line, row in enumerate(rows[1:], 2):
        raw = row[i].strip() if i < len(row) else ""
        if not raw:
            continue
        if numeric:
            try:
                include = numeric(_number(raw), target)
            except Problem as exc:
                raise Problem(f"第 {line} 行「{criterion.column}」无法比较。{exc}") from exc
        else:
            include = (raw == target) == (criterion.op == "=")
        if include:
            selected.append(row)
    if len(selected) == 1:
        raise Problem("没有符合筛选条件的数据行，未执行汇总。")
    return selected, dict(
        column=criterion.column,
        operator=criterion.op,
        value=criterion.value,
        matched=len(selected) - 1,
        total=len(rows) - 1,
    )
