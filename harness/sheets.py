"""Bounded spreadsheet I/O shared by both read scopes. Calculations use unabridged values."""

import csv
import io
import itertools
import zipfile
from pathlib import Path

from .common import Problem, as_text, clip, encode
from .criteria import select_rows

MAX_DATA_ROWS = 5000
MAX_COLUMNS = 60
MAX_CHARS = 600
MAX_BYTES = 8_000_000


def _check_size(values):
    if len(values) > MAX_DATA_ROWS + 1:
        raise Problem("表格超出 5000 数据行范围（含中间空行），无法对部分数据统计，请先拆分表格。")
    for row in values:
        if len(row) > MAX_COLUMNS or any(len(value) > MAX_CHARS for value in row):
            raise Problem("表格超出 60 列或单元格超过 600 字符，无法对截断的数据统计，请缩小范围。")


def _excel_rows(tab, start, rows):
    # Imported spreadsheets sometimes advertise A1:A1 for nonempty tables.
    tab.reset_dimensions()
    return tab.iter_rows(min_row=start, max_row=start + rows - 1)


def _spreadsheet(path, sheet, start, rows, complete):
    import openpyxl

    # Both passes must observe the same snapshot if the user saves during a read.
    with path.open("rb") as f:
        data = f.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise Problem("工作簿大于 8 MB。")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist()) > 40_000_000:
            raise Problem("工作簿解压后过大。")

    def workbook(cached=False):
        return openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=cached, keep_links=False)

    issues = {}
    formulas = False
    values = []

    def cell_text(cell, index, line):
        if cell.data_type == "e" or cell.data_type == "f" or cell.value is None:
            reason = "包含错误值" if cell.data_type == "e" else "公式没有保存计算结果"
            issues.setdefault(
                index, f"第 {line} 行第 {index + 1} 列{reason}，请在电子表格软件中重新计算并保存。"
            )
            return f"[{reason}]"
        value = str(cell.value)
        if complete and len(value) > MAX_CHARS:
            raise Problem("单元格超过 600 字符，无法对截断的数据统计，请缩小范围。")
        return value if complete else clip(value, MAX_CHARS)

    book = workbook()
    try:
        titles = book.sheetnames
        if sheet and sheet not in titles:
            raise Problem("找不到该工作表。现有工作表为 " + "、".join(titles[:15]))
        tab = book[sheet] if sheet else book.active
        if not hasattr(tab, "iter_rows"):
            raise Problem("该工作表没有可读取的数据行。")
        title, height, width = tab.title, tab.max_row, tab.max_column
        if complete and height and height > MAX_DATA_ROWS + 1:
            raise Problem("工作表超出 5000 数据行范围（含中间空行），请先拆分表格或清理多余行。")
        for line, row in enumerate(_excel_rows(tab, start, rows), start):
            if complete and len(row) > MAX_COLUMNS and any(c.value is not None for c in row[MAX_COLUMNS:]):
                raise Problem("工作表超过 60 列，无法对部分列统计，请先选取需要的列。")
            cells = []
            for index, cell in enumerate(row[:MAX_COLUMNS]):
                if cell.data_type == "f":
                    # A missing cached result must never look like an empty cell.
                    formulas = True
                    cells.append(None)
                else:
                    cells.append("" if cell.value is None else cell_text(cell, index, line))
            values.append(cells)
    finally:
        book.close()
    if formulas:
        book = workbook(cached=True)
        try:
            for offset, row in enumerate(_excel_rows(book[title], start, rows)):
                for index, old in enumerate(values[offset]):
                    if old is None:
                        values[offset][index] = cell_text(row[index], index, start + offset)
        finally:
            book.close()
    if complete:
        _check_size(values)
    while values and not any(values[-1]):
        values.pop()
    columns = min(MAX_COLUMNS, max([width or 0, *(len(row) for row in values)]))
    for row in values:
        row.extend([""] * (columns - len(row)))
    result = dict(sheets=titles, sheet=title, start=start, totalRows=height, rows=values)
    if issues:
        result["issues"] = [{"index": k + 1, "reason": v} for k, v in issues.items()]
    return result


class SheetReader:
    """The concrete reader supplies the file access policy via path()."""

    def path(self, raw: str, file=False) -> Path:
        raise NotImplementedError

    def sheet(self, path, sheet="", start=1, rows=50, *, complete=False):
        p = self.path(path, True)
        if not p.exists() or p.stat().st_size > MAX_BYTES:
            raise Problem("工作簿不存在或大于 8 MB。")
        suffix = p.suffix.lower()
        if suffix in (".csv", ".tsv"):
            reader = csv.reader(
                io.StringIO(as_text(p.read_bytes()), newline=""),
                delimiter="," if suffix == ".csv" else "\t",
                strict=True,
            )
            try:
                values = list(itertools.islice(reader, start - 1, start - 1 + rows))
            except csv.Error as exc:
                raise Problem("表格格式异常或单个字段过大，请检查分隔符和引号。") from exc
            if complete:
                _check_size(values)
            else:
                values = [[clip(x, MAX_CHARS) for x in row[:MAX_COLUMNS]] for row in values]
            return {"rows": values, "start": start}
        if suffix != ".xlsx":
            raise Problem("表格仅支持 csv、tsv 或 xlsx。")
        try:
            return _spreadsheet(p, sheet, start, rows, complete)
        except (Problem, OSError):
            raise
        except Exception as exc:
            raise Problem("无法读取工作簿，请检查文件是否损坏、加密或并非 XLSX 格式。") from exc

    def summarize(self, path, sheet="", *, evidence=False, instruction=""):
        from decimal import Decimal, InvalidOperation, localcontext

        result = self.sheet(path, sheet=sheet, start=1, rows=MAX_DATA_ROWS + 2, complete=True)
        rows, scope = select_rows(result, instruction)
        if not rows:
            raise Problem("工作表为空。")
        stats = []
        issues = result.get("issues", [])
        invalid = {issue["index"] for issue in issues}
        for idx, header in enumerate(rows[0]):
            if idx + 1 in invalid:
                continue
            values = []
            empty = 0
            for row in rows[1:]:
                s = str(row[idx]).strip() if idx < len(row) else ""
                if not s:
                    empty += 1
                    continue
                try:
                    if len(s) > 120:
                        continue
                    n = Decimal(s)
                    if n.is_finite() and abs(n.adjusted()) < 40:
                        values.append(n)
                except InvalidOperation:
                    pass
            if values:
                with localcontext() as ctx:
                    ctx.prec = 220
                    total = sum(values)
                    average = round(total / len(values), 4)
                stats.append(
                    dict(
                        column=header,
                        index=idx + 1,
                        count=len(values),
                        empty=empty,
                        other=len(rows) - 1 - len(values) - empty,
                        sum=str(total),
                        mean=str(average),
                        minimum=str(min(values)),
                        maximum=str(max(values)),
                    )
                )
                if (evidence or scope) and len(values) <= 12 and all(len(str(v)) < 50 for v in values):
                    stats[-1]["terms"] = [str(v) for v in values]
        summary = {"source": path, "rows": len(rows) - 1, "numeric": stats, "columns": rows[0]}
        if scope:
            summary["filter"] = scope
        if issues:
            if not stats:
                raise Problem(issues[0]["reason"])
            summary["issues"] = issues
        return summary

    def grouped(self, path, by, value, operation="sum", sheet="", *, instruction=""):
        """Return bounded, Excel-ready aggregates. Never fill missing values with invented amounts."""
        from decimal import Decimal, InvalidOperation, localcontext

        source = self.sheet(path, sheet=sheet, start=1, rows=MAX_DATA_ROWS + 2, complete=True)
        rows, scope = select_rows(source, instruction)
        if len(rows) < 2:
            raise Problem("分组统计支持带表头的 1 到 5000 行数据。")
        headers = [v.strip() for v in rows[0]]
        if any(headers.count(v.strip()) != 1 or not v.strip() for v in (by, value)):
            raise Problem("分组和数值字段必须匹配唯一列名。请重新核对第一行。")
        category, metric = headers.index(by.strip()), headers.index(value.strip())
        for issue in source.get("issues", []):
            if issue["index"] in (category + 1, metric + 1):
                raise Problem(issue["reason"])
        if category == metric and operation != "count":
            raise Problem("请选择不同的分组列和数值列。")
        titles = {"sum": "合计", "mean": "均值", "min": "最小值", "max": "最大值", "count": "计数"}
        if operation not in titles:
            raise Problem("不支持这种统计方法。")
        groups, skipped = {}, 0
        locations = {id(row): line for line, row in enumerate(source["rows"], 1)} if scope else {}
        for offset, row in enumerate(rows[1:], start=2):
            line = locations.get(id(row), offset)
            if not any(str(v).strip() for v in row):
                skipped += 1
                continue
            key = row[category].strip() if category < len(row) else ""
            raw = row[metric].strip() if metric < len(row) else ""
            if not key:
                raise Problem(f"第 {line} 行缺少分组字段，已停止统计。")
            if not raw:
                skipped += 1
                continue
            if len(key) > 500 or len(raw) > 120:
                raise Problem(f"第 {line} 行字段过长，无法可靠统计。")
            if operation == "count":
                number = Decimal(1)
            else:
                try:
                    number = Decimal(raw)
                    if not number.is_finite() or abs(number.adjusted()) >= 40:
                        raise InvalidOperation
                except InvalidOperation:
                    raise Problem(f"第 {line} 行的 {value} 不是可计算的数字。请检查单位与格式。") from None
            groups.setdefault(key, []).append(number)
            if len(groups) > 499:
                raise Problem("分组多于 499 项，请缩小范围。")
        if not groups:
            raise Problem("没有可用于分组统计的数据。")
        report = [[headers[category], headers[metric] + titles[operation]]]
        with localcontext() as ctx:
            ctx.prec = 220
            for key, numbers in groups.items():
                if operation == "mean":
                    result = round(sum(numbers) / len(numbers), 4)
                elif operation == "min":
                    result = min(numbers)
                elif operation == "max":
                    result = max(numbers)
                else:
                    result = sum(numbers)
                if len(result.normalize().as_tuple().digits) > 15 or abs(result) >= Decimal("1e15"):
                    cell = str(result)
                else:
                    cell = int(result) if result == int(result) else float(result)
                report.append([key, cell])
        return dict(
            source=path,
            by=by,
            value=value,
            operation=operation,
            **({"filter": scope} if scope else {}),
            groups=len(groups),
            skipped=skipped,
            rows=report,
        )


def make_workbook(rows, sheet):
    import openpyxl
    from openpyxl.styles import Font, PatternFill

    book = openpyxl.Workbook()
    tab = book.active
    tab.title = sheet
    tab.freeze_panes = "A2"
    bold = Font(color="FFFFFF", bold=True)
    fill = PatternFill("solid", fgColor="24685A")
    widths = {}
    # tab.max_row and tab[row] both rescan the sheet. Work only on new cells.
    for i, row in enumerate(rows, 1):
        for j, value in enumerate(row, 1):
            c = tab.cell(row=i, column=j, value=value)
            if c.data_type == "f":
                c.data_type = "s"
            if i == 1:
                c.font = bold
                c.fill = fill
            measured = len(str(value if value is not None else "").encode("gb18030", errors="replace")) + 3
            widths[c.column_letter] = min(48, max(widths.get(c.column_letter, 12), measured))
    for letter, width in widths.items():
        tab.column_dimensions[letter].width = width
    tab.auto_filter.ref = tab.dimensions
    stream = io.BytesIO()
    book.save(stream)
    preview = f"{len(rows)} 行 × {len(widths)} 列\n" + clip(encode(rows), 7500)
    return stream.getvalue(), preview
