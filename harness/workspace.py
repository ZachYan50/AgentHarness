"""Scoped file access and reversible edits. Shell, desktop and MCP are separate trust boundaries."""

from __future__ import annotations

from collections import deque
import difflib
import hashlib
import os
import re
import tempfile
from pathlib import Path

from .common import Problem, as_text, clean, clip, rename_new
from .sheets import SheetReader, make_workbook

PRIVATE = {
    ".git",
    ".ssh",
    ".aws",
    ".gnupg",
    ".azure",
    ".kube",
    ".npmrc",
    ".pypirc",
    ".netrc",
    "credentials",
    "credentials.json",
    "id_rsa",
    "id_ed25519",
    "harness.db",
    "desktop.ini",
}
SKIP = {"node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".cache"}
SAFE_NEW = {".txt", ".md", ".log", ".json", ".csv", ".tsv", ".xlsx", ".yaml", ".yml", ".xml"}
MAX_FILE = 2_000_000


def private(name):
    n = name.casefold()
    return (
        n in PRIVATE
        or n.startswith((".env", ".git", "harness.db", "~$"))
        or n.endswith((".key", ".pem", ".pfx", ".dpapi", ".p12", ".secret"))
    )


def check_root(raw, home: Path):
    if not raw or str(raw).startswith(("\\\\", "//")):
        raise Problem("请选择一个本机工作目录。")
    p = Path(raw)
    if not p.is_absolute() or not p.is_dir():
        raise Problem("工作区不可用，请重新选择目录。")
    p = p.resolve()
    if p == Path(p.anchor) or p == Path.home() or p == home or p.is_relative_to(home) or home.is_relative_to(p):
        raise Problem("请选用专门的子目录，避免磁盘根目录、用户主目录或应用数据目录。")
    if any(private(part) for part in p.parts):
        raise Problem("不能将受保护的目录用作工作区。")
    return p


def _snapshot(path):
    if not path.exists():
        return None
    size = path.stat().st_size
    if not path.is_file() or size > MAX_FILE:
        raise Problem("目标不是普通文件或大于 2 MB，无法安全备份。")
    with path.open("rb") as f:
        data = f.read(size + 1)
    if len(data) != size:
        raise Problem("读取时文件大小已改变，无法安全备份。")
    return data


def _digest(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


def digest(path):
    return _digest(_snapshot(path))


def atomic(path, data, replace=False, *, validate=None):
    """Validate again after fsync, immediately before publication."""
    path.parent.mkdir(exist_ok=True, parents=True)
    staging = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, prefix=".ah-") as tmp:
            staging = Path(tmp.name)
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        if validate is not None:
            validate()
        if replace:
            staging.replace(path)
        else:
            rename_new(staging, path)
        staging = None
    finally:
        if staging is not None:
            staging.unlink(missing_ok=True)


class Workspace(SheetReader):
    def __init__(self, root, store, sid):
        self.store, self.sid = store, sid
        self.root = check_root(root, store.home)

    def path(self, raw: str, file=False):
        if not isinstance(raw, str) or not raw.strip() or len(raw) > 480:
            raise Problem("请提供工作区内的相对路径。")
        win = Path(raw)
        if not win.anchor and win.parts:
            prefix = win.parts[0]
            aliases = {
                "桌面",
                "下载",
                "文档",
                "图片",
                "音乐",
                "视频",
                "用户目录",
                "desktop",
                "downloads",
                "documents",
                "pictures",
                "videos",
                "music",
            }
            if (
                (prefix.casefold() in aliases and not (self.root / prefix).exists())
                or prefix == "~"
                or re.fullmatch(r"%[^%]+%", prefix)
            ):
                raise Problem("该目录名称可能指向工作区以外。请用工作区内的文件名或完整路径。")
        if win.is_absolute():
            try:
                win = win.relative_to(self.root)
                raw = str(win)
            except ValueError:
                raise Problem(
                    "只允许修改当前工作区内的文件。工作区外的文件可以读取，请将结果另存到工作区。"
                ) from None
        if win.anchor or re.search(r'[:<>|?*"\x00-\x1f]', raw):
            raise Problem("只允许工作区内的相对路径。")
        p = self.root
        if p.is_symlink() or p.is_junction() or p.resolve() != p:
            raise Problem("工作区路径已改变。")
        for part in win.parts:
            if part in ("..", ".") or part.endswith((" ", ".")) or private(part) or os.path.isreserved(part):
                raise Problem("该路径含上级目录、受保护文件或保留名称。")
            p /= part
            if p.is_symlink() or p.is_junction() or (p.is_file() and p.stat().st_nlink > 1):
                raise Problem("工作区不允许链接或目录联接。")
        if not p.resolve().is_relative_to(self.root) or file and (p == self.root or p.is_dir()):
            raise Problem("目标必须是工作区内的文件。")
        return p

    def rel(self, path):
        return path.relative_to(self.root).as_posix()

    def list(self, path=".", depth=1):
        parent = self.path(path)
        if not parent.is_dir():
            raise Problem("该目录尚不存在。写入和 move_file 会自动创建目标目录，无需另建或单独询问。")
        out, queue = [], deque([(parent, 1)])
        while queue:
            folder, level = queue.popleft()
            with os.scandir(folder) as items:
                for item in items:
                    if private(item.name) or item.name in SKIP:
                        continue
                    try:
                        p = self.path(self.rel(Path(item.path)))
                        d = p.is_dir()
                        out.append(
                            {
                                "path": self.rel(p),
                                "type": "directory" if d else "file",
                                "bytes": 0 if d else p.stat().st_size,
                            }
                        )
                        if d and level < depth:
                            queue.append((p, level + 1))
                    except (OSError, Problem):
                        continue
                    if len(out) >= 250:
                        return {"items": out, "truncated": True}
        return {"items": sorted(out, key=lambda x: (x["type"], x["path"].lower())), "truncated": False}

    def read(self, path, start=1, lines=160):
        p = self.path(path, True)
        if not p.exists():
            raise Problem("找不到文件。请先查看目录。")
        if p.stat().st_size > MAX_FILE:
            raise Problem("文本读取上限为 2 MB。")
        data = as_text(p.read_bytes()).splitlines()
        return {
            "path": self.rel(p),
            "totalLines": len(data),
            "start": start,
            "text": clip("\n".join(data[start - 1 : start - 1 + lines]), 22000),
        }

    def search(self, query, path="."):
        matches = []
        needle = query.casefold()
        target = self.path(path)
        if target.is_file():
            tree = {
                "items": [{"type": "file", "path": self.rel(target), "bytes": target.stat().st_size}],
                "truncated": False,
            }
        else:
            tree = self.list(path, 5)
        for it in tree["items"]:
            if it["type"] != "file" or it["bytes"] > 350000:
                continue
            try:
                lines = as_text(self.path(it["path"], True).read_bytes()).splitlines()
            except (OSError, Problem):
                continue
            for i, s in enumerate(lines, 1):
                if needle in s.casefold():
                    matches.append({"path": it["path"], "line": i, "text": clip(s, 260)})
                    if len(matches) >= 60:
                        return {"matches": matches, "truncated": True}
        return {"matches": matches, "truncated": tree["truncated"]}

    def check_moves(self, operations):
        """Catch predictable batch conflicts before asking to move the first file."""
        seen = set()
        for args in operations:
            source = self.path(args["path"], True)
            target = self.path(args["destination"], True)
            if not source.is_file() or source.stat().st_size > MAX_FILE:
                raise Problem(f"无法移动 {self.rel(source)}。请检查源文件是否存在且不超过 2 MB。")
            if (
                target in seen
                or target.exists()
                or any(p.exists() and not p.is_dir() for p in target.parents if p.is_relative_to(self.root))
            ):
                raise Problem(f"目标路径 {self.rel(target)} 冲突，未开始批量移动。")
            seen.add(target)

    def prepare(self, tool, args):
        p = self.path(args["path"], True)
        prev = _snapshot(p)
        before = _digest(prev)
        spec = {"path": self.rel(p), "before": before}
        if tool == "move_file":
            dest = self.path(args["destination"], True)
            if before is None or dest.exists():
                raise Problem("源文件不存在或目标文件已存在，移动不会覆盖。")
            spec.update(destination=self.rel(dest), after=before)
            return spec, None, prev, False, f"{spec['path']} → {spec['destination']}"
        if tool == "write_sheet":
            if p.suffix.lower() != ".xlsx":
                raise Problem("请使用 .xlsx 文件名。")
            data, preview = make_workbook(args["rows"], args.get("sheet") or "数据")
        else:
            if p.suffix.lower() == ".xlsx":
                raise Problem("请用 write_sheet 写入工作簿。")
            original = as_text(prev) if prev is not None else ""
            if tool == "edit_text":
                find = args["old"]
                replace = args["new"]
                if "\r\n" in original and "\n" not in original.replace("\r\n", ""):
                    find = find.replace("\r\n", "\n").replace("\n", "\r\n")
                    replace = replace.replace("\r\n", "\n").replace("\n", "\r\n")
                if original.count(find) != 1:
                    raise Problem("原文必须在文件中精确出现一次，请先重新读取并提供足够上下文。")
                updated = original.replace(find, replace, 1)
                encoding = "utf-8-sig" if prev and prev.startswith(b"\xef\xbb\xbf") else "utf-8"
                if prev and original.encode(encoding) != prev:
                    encoding = "gb18030"
                data = updated.encode(encoding)
            else:
                updated = args["content"]
                data = updated.encode()
            preview = clip(
                "\n".join(
                    difflib.unified_diff(
                        original.splitlines(),
                        updated.splitlines(),
                        fromfile="修改前",
                        tofile="修改后",
                        lineterm="",
                    )
                ),
                9000,
            )
        if len(data) > MAX_FILE:
            raise Problem("写入超过 2 MB。")
        spec["after"] = hashlib.sha256(data).hexdigest()
        if spec["after"] == before:
            raise Problem("文件内容完全相同，无需再次写入。")
        auto = (
            before is None
            and p.suffix.lower() in SAFE_NEW
            and not any(part.startswith(".") for part in Path(args["path"]).parts)
        )
        return spec, data, prev, auto, clean(preview)

    def _unchanged(self, name, expected):
        path = self.path(name, True)
        if digest(path) != expected:
            raise Problem("确认期间文件已被其他程序更改，请重新读取。")
        return path

    def commit(self, spec, data, prev):
        if _digest(prev) != spec["before"] or ("destination" not in spec and _digest(data) != spec["after"]):
            raise Problem("更改内容与确认时不一致，请重新读取。")
        p = self._unchanged(spec["path"], spec["before"])
        ident = self.store.save_undo(self.sid, spec, prev)
        try:
            if "destination" in spec:
                target = self.path(spec["destination"], True)
                target.parent.mkdir(exist_ok=True, parents=True)
                self._unchanged(spec["path"], spec["before"])
                rename_new(p, self.path(spec["destination"], True))
            else:
                target = p
                atomic(
                    target,
                    data,
                    prev is not None,
                    validate=lambda: self._unchanged(spec["path"], spec["before"]),
                )
        except BaseException:
            self.store.drop_undo(ident)
            raise
        # The change succeeded even if a subsequent read fails. Return its
        # rollback ID to the log and never present an unverified write as a success.
        try:
            verified = digest(self.path(self.rel(target), True)) == spec["after"]
        except (OSError, Problem):
            verified = False
        return {
            "path": self.rel(target),
            "bytes": len(prev if "destination" in spec else data),
            "verified": verified,
        }, ident

    def undo(self, ident):
        spec, prev = self.store.get_undo(self.sid, ident)
        if _digest(prev) != spec["before"]:
            raise Problem("备份内容不完整，已保留当前文件。")
        p = self.path(spec["path"], True)
        name = spec.get("destination", spec["path"])
        target = self.path(name, True)
        if digest(target) != spec["after"]:
            raise Problem("文件已在外部更改或移除，不能自动撤销。")
        if target != p:
            if p.exists():
                raise Problem("原路径已存在文件，不能覆盖。")
            p.parent.mkdir(exist_ok=True, parents=True)
            rename_new(self._unchanged(name, spec["after"]), self.path(spec["path"], True))
        elif prev is None:
            p.unlink()
        else:
            atomic(p, prev, True, validate=lambda: self._unchanged(name, spec["after"]))
        self.store.drop_undo(ident)
        return self.rel(target)
