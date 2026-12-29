"""Read-only access to regular local files under the account's existing permissions."""

from __future__ import annotations

import ctypes
from datetime import datetime
import fnmatch
import heapq
import io
import os
from pathlib import Path
import re
import string
import time
import zipfile

from .common import Problem, clip
from .sheets import SheetReader


FAMILIES = {
    "word": {"doc", "docx", "docm", "dotx", "wps", "odt", "rtf"},
    "excel": {"xls", "xlsx", "xlsm", "xlsb", "et", "ods"},
    "slides": {"ppt", "pptx", "pptm", "dps", "odp"},
    "image": {"jpg", "jpeg", "png", "webp", "heic", "gif", "bmp", "tif", "tiff", "avif", "svg"},
    "video": {"mp4", "mkv", "mov", "webm", "avi", "wmv", "flv", "m4v", "mpeg", "mpg"},
    "audio": {"wav", "mp3", "flac", "ogg", "opus", "m4a", "aac", "wma", "aiff"},
    "text": {"txt", "md", "log", "rst", "text"},
    "archive": {"zip", "7z", "rar", "tar", "gz", "xz", "bz2", "tgz"},
}


def local_drive(anchor):
    return bool(re.fullmatch(r"[a-zA-Z]:\\", anchor)) and ctypes.windll.kernel32.GetDriveTypeW(str(anchor)) in (
        2,
        3,
        5,
        6,
    )


def drives():
    bits = ctypes.windll.kernel32.GetLogicalDrives()
    return [
        c + ":\\" for i, c in enumerate(string.ascii_uppercase) if bits & (1 << i) and local_drive(c + ":\\")
    ]


def places():
    home = Path.home()
    result = {"用户目录": home, "下载": home / "Downloads"}
    for label, code, default in [
        ("桌面", 0x10, "Desktop"),
        ("文档", 5, "Documents"),
        ("图片", 0x27, "Pictures"),
        ("视频", 0xE, "Videos"),
        ("音乐", 0xD, "Music"),
    ]:
        data = ctypes.create_unicode_buffer(32768)
        result[label] = (
            Path(data.value)
            if ctypes.windll.shell32.SHGetFolderPathW(None, code | 0x4000, None, 0, data) == 0
            else home / default
        )
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        ) as key:
            value = winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")[0]
            result["下载"] = Path(os.path.expandvars(value))
    except OSError:
        pass
    return result


def resolve_file(root, raw):
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 3000:
        raise Problem("请提供本机文件或目录路径。")
    name = raw.strip().strip('"').replace("/", "\\")
    if name.startswith("\\\\") or name.startswith("\\") or any(ord(ch) < 32 for ch in name):
        raise Problem("只能读取本机磁盘的普通文件，不支持网络路径和设备路径。")
    if re.match(r"^[a-zA-Z]:$", name):
        name += "\\"
    if name.startswith("~\\") or name == "~":
        name = str(Path.home()) + name[1:]
    var = re.match(
        r"^%(USERPROFILE|LOCALAPPDATA|APPDATA|WINDIR|HOMEDRIVE|PROGRAMDATA|PROGRAMFILES|TEMP|PUBLIC|ONEDRIVE)%(?:\\|$)",
        name,
        re.I,
    )
    if var:
        name = os.path.expandvars(name)
    if name.split("\\", 1)[0].lower() in (
        "桌面",
        "下载",
        "文档",
        "音乐",
        "图片",
        "视频",
        "用户目录",
        "desktop",
        "downloads",
        "documents",
        "pictures",
        "videos",
        "music",
    ):
        alias, _, end = name.partition("\\")
        names = places()
        key = {
            "desktop": "桌面",
            "downloads": "下载",
            "documents": "文档",
            "pictures": "图片",
            "videos": "视频",
            "music": "音乐",
        }.get(alias.lower(), alias)
        if not (root / alias).exists():
            name = str(names[key] / end)
    path = Path(name)
    if (
        path.drive
        and not path.is_absolute()
        or any(os.path.isreserved(s) for s in path.parts if s != path.anchor)
    ):
        raise Problem("请使用完整本地路径，不能使用保留设备名称或数据流。")
    if not path.is_absolute():
        path = root / path
    if not local_drive(path.anchor):
        raise Problem("只允许本机磁盘，不支持网络盘和设备路径。")
    # Reject a junction to a remote resource before following it.
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current = current / part
        if current.is_symlink() or current.is_junction():
            target = os.readlink(current)
            if (
                target.lower().startswith(("\\\\?\\unc\\", "\\??\\unc\\"))
                or target.startswith("\\\\")
                and not target.startswith("\\\\?\\")
            ):
                raise Problem("链接指向网络资源。")
    path = path.resolve()
    if not local_drive(path.anchor):
        raise Problem("路径指向非本机磁盘。")
    return path


def doc_lines(path, start, count):
    """Bounded extraction with no external relationships, macros, or executable document code."""
    if path.stat().st_size > 100_000_000:
        raise Problem("文档过大，自动提取正文上限为 100 MB。可用 read_bytes 分段查看。")
    if path.suffix.lower() == ".pdf":
        from pypdf import PdfReader

        try:
            with path.open("rb") as f:
                book = PdfReader(f, strict=False)
                if book.is_encrypted and not book.decrypt(""):
                    raise Problem("PDF 受密码保护，请解密后再读取。")
                n = len(book.pages)
                text = []
                end = min(n, start - 1 + min(6, count))
                for page in range(start - 1, end):
                    value = book.pages[page].extract_text()
                    if value and value.strip():
                        text.append(f"第 {page + 1} 页\n" + clip(value.strip(), 10000))
                if not text:
                    raise Problem("所选页面无可提取文字，可能是扫描件或已超出页数。")
                return {
                    "pages": n,
                    "startPage": start,
                    "throughPage": end,
                    "text": clip("\n".join(text), 24000),
                }
        except (Problem, OSError):
            raise
        except Exception as e:
            raise Problem("无法解析这份 PDF。请确认它包含可提取的文字。") from e
    from defusedxml.ElementTree import fromstring

    try:
        with zipfile.ZipFile(path) as doc:
            if path.suffix.lower() == ".pptx":
                files = sorted(
                    (p for p in doc.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", p)),
                    key=lambda p: int(re.search(r"(\d+)\.xml", p)[1]),
                )
            else:
                files = ["word/document.xml"]
            if len(files) > 2500 or sum(doc.getinfo(x).file_size for x in files) > 50_000_000:
                raise Problem("压缩文档展开后过大。")
            lines = []
            for i, name in enumerate(files, 1):
                if name.startswith("ppt/"):
                    lines.append(f"第 {i} 张幻灯片")
                element = fromstring(doc.read(name))
                for para in element.iter():
                    if para.tag.endswith("}p"):
                        value = "".join(
                            (n.text or "")
                            if n.tag.endswith("}t")
                            else " "
                            if n.tag.endswith(("}br", "}tab"))
                            else ""
                            for n in para.iter()
                        )
                        if value.strip():
                            lines.append(value.strip())
            return dict(
                totalLines=len(lines),
                start=start,
                text=clip("\n".join(lines[start - 1 : start - 1 + count]), 22000),
            )
    except (Problem, OSError):
        raise
    except Exception as e:
        raise Problem("无法提取 Office 文档正文，请检查文件格式或加密状态。") from e


def text_encoding(head):
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    if b"\x00" in head:
        return None
    import codecs

    try:
        codecs.getincrementaldecoder("utf-8-sig")().decode(head, final=False)
        return "utf-8-sig"
    except UnicodeError:
        return "gb18030"


class LocalFiles(SheetReader):
    def __init__(self, root, stop=None):
        self.root = Path(root)
        self.stop = stop

    def cancelled(self):
        return bool(self.stop and self.stop.is_set())

    def path(self, raw, file=False):
        p = resolve_file(self.root, raw)
        if file:
            if not p.exists():
                raise Problem(f"找不到文件 {raw}，请确认路径。")
            if not p.is_file():
                raise Problem("需要本机普通文件。")
        return p

    def rel(self, path):
        return path.relative_to(self.root).as_posix() if path.is_relative_to(self.root) else str(path)

    def locations(self):
        return dict(
            workspace=str(self.root),
            drives=drives(),
            folders={key: str(val) for key, val in places().items() if local_drive(val.anchor)},
        )

    def info(self, path):
        p = self.path(path)
        st = p.stat()
        return dict(
            path=str(p),
            type="directory" if p.is_dir() else "file",
            bytes=st.st_size,
            modified=datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
        )

    def raw(self, path, offset=0, size=128):
        p = self.path(path, True)
        with p.open("rb") as f:
            f.seek(offset)
            data = f.read(size)
        return dict(
            path=self.rel(p), bytes=p.stat().st_size, offset=offset, hex=data.hex(" "), next=offset + len(data)
        )

    def read(self, path, start=1, lines=160):
        p = self.path(path, True)
        file = self.rel(p)
        if p.suffix.lower() in (".docx", ".pptx", ".pdf"):
            return {"path": file, **doc_lines(p, start, lines)}
        if p.suffix.lower() == ".xlsx":
            return {"path": file, **self.sheet(path, start=start, rows=min(lines, 150))}
        with p.open("rb") as f:
            enc = text_encoding(f.read(40000))
            if not enc:
                return {**self.raw(path), "note": "二进制文件，已显示开头字节，可用 read_bytes 按偏移读取。"}
            f.seek(0)
            with io.TextIOWrapper(f, encoding=enc, errors="replace") as stream:
                values = []
                done = True
                read = 0
                length = 0
                for i in range(1, start + lines):
                    if self.cancelled():
                        raise Problem("已停止读取。")
                    line = stream.readline(1024 * 1024)
                    if not line:
                        break
                    read = i
                    if i >= start:
                        values.append(line.rstrip("\r\n"))
                        length += len(values[-1]) + (len(values) > 1)
                    if len(line) >= 1024 * 1024 and not line.endswith("\n"):
                        return dict(
                            path=file,
                            start=start,
                            text=clip("\n".join(values), 22000),
                            truncated=True,
                            note="单行超过 1 MB。请用 read_bytes 指定字节范围。",
                        )
                    if length > 22000:
                        done = False
                        break
                else:
                    done = not stream.read(1)
        body = "\n".join(values)
        result = dict(path=file, start=start, text=clip(body, 22000), truncated=not done or len(body) > 22000)
        if done:
            result["totalLines"] = read
        return result

    def _walk(self, roots, depth, secs=9, stats=None):
        from collections import deque

        seen = set()
        deadline = time.monotonic() + secs
        queue = deque((p, 1) for p in roots)
        while queue:
            folder, level = queue.popleft()
            if folder in seen:
                continue
            seen.add(folder)
            if self.cancelled() or time.monotonic() > deadline:
                yield None
                return
            try:
                with os.scandir(folder) as contents:
                    for item in contents:
                        if self.cancelled() or time.monotonic() > deadline:
                            yield None
                            return
                        try:
                            if item.is_symlink() or item.is_junction():
                                continue
                            p = Path(item.path)
                            directory = item.is_dir(follow_symlinks=False)
                            if directory and level < depth:
                                queue.append((p, level + 1))
                            yield (p, directory, item)
                        except OSError:
                            if stats is not None:
                                stats["skipped"] += 1
                            continue
            except OSError:
                if stats is not None:
                    stats["skipped"] += 1
                if len(roots) == 1 and level == 1:
                    raise
                continue

    def _entry(self, item):
        p, d, entry = item
        try:
            size = 0 if d else entry.stat(follow_symlinks=False).st_size
        except OSError:
            size = None
        return dict(path=self.rel(p), type="directory" if d else "file", bytes=size)

    def list(self, path=".", depth=1, offset=0):
        p = self.path(path)
        if not p.is_dir():
            raise Problem("目录不存在或不可访问，请核对路径。")
        rows = []
        cut = False
        for i, item in enumerate(self._walk([p], depth)):
            if item is None or len(rows) >= 250:
                cut = True
                break
            if i >= offset:
                rows.append(self._entry(item))
        return dict(
            items=sorted(rows, key=lambda r: (r["type"], r["path"].lower())),
            truncated=cut,
            offset=offset,
            next=offset + len(rows),
        )

    def find(self, query, path=".", limit=45, kind=None, order=None, count=False, recursive=True):
        all_disks = path in ("*", "电脑", "这台电脑", "全部磁盘", "此电脑")
        if all_disks:
            roots = (
                [self.root]
                + [p for p in places().values() if local_drive(p.anchor) and p.is_dir()]
                + [Path(p) for p in drives()]
            )
        else:
            roots = [self.path(path)]
            if not roots[0].is_dir():
                raise Problem("查找文件名时请指定目录。")
        pat = query.casefold()
        wildcard = "*" in pat or "?" in pat
        rows, top = [], []
        cut = False
        stats = {"skipped": 0, "matched": 0}
        depth = (100 if all_disks else 60) if recursive else 1
        family = FAMILIES.get(kind)
        for item in self._walk(roots, depth, secs=14, stats=stats):
            if item is None:
                cut = True
                break
            p, directory, entry = item
            if kind and directory != (kind == "directory"):
                continue
            if family and p.suffix.lower().lstrip(".") not in family:
                continue
            lower = p.name.casefold()
            if pat != "*" and not (fnmatch.fnmatchcase(lower, pat) if wildcard else pat in lower):
                continue
            if order:
                if directory:
                    continue
                try:
                    st = entry.stat(follow_symlinks=False)
                    score = st.st_size if order == "largest" else st.st_mtime_ns
                    modified = datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")
                except (OSError, ValueError, OverflowError):
                    stats["skipped"] += 1
                    continue
                # Retain only the top N paths, including for whole-disk requests.
                stats["matched"] += 1
                if len(top) < limit or score > top[0][0]:
                    row = dict(path=self.rel(p), type="file", bytes=st.st_size, modified=modified)
                    entry_tuple = (score, -stats["matched"], row)
                    if len(top) < limit:
                        heapq.heappush(top, entry_tuple)
                    else:
                        heapq.heapreplace(top, entry_tuple)
                continue
            if len(rows) >= limit and not count:
                cut = True
                break
            stats["matched"] += 1
            if len(rows) < limit:
                rows.append(self._entry(item))
        if order:
            rows = [row for _, _, row in sorted(top, reverse=True)]
        return dict(query=query, items=rows, truncated=cut, scope=path, recursive=recursive, **stats)

    def _matches(self, stream, needle, deadline):
        # Chunk a physical line, keeping enough overlap for a split match and
        # its context. A minified file still has exactly one first line.
        line = 1
        carry = ""
        matched = False
        continued = False
        while True:
            if self.cancelled() or time.monotonic() > deadline:
                yield None
                return
            block = stream.readline(65536)
            if not block:
                return
            if line > 2_000_000:
                yield None
                return
            if not matched:
                text = carry + block
                folded = text.casefold()
                pos = folded.find(needle)
                if pos >= 0:
                    if len(folded) != len(text):
                        offset = 0
                        for index, char in enumerate(text):
                            offset += len(char.casefold())
                            if offset > pos:
                                pos = index
                                break
                    begin = max(0, pos - 100)
                    fragment = text[begin : begin + 300].rstrip()
                    if begin or continued:
                        fragment = "…" + fragment
                    if begin + 300 < len(text.rstrip()):
                        fragment += "…"
                    yield line, fragment
                    matched = True
                else:
                    carry = text[-(len(needle) + 100) :]
                    continued = continued or len(carry) < len(text)
            if block.endswith("\n"):
                line += 1
                carry = ""
                matched = continued = False

    def search(self, query, path="."):
        if not query.strip():
            raise Problem("请提供搜索的文本片段。")
        p = self.path(path)
        if not p.exists():
            raise Problem("找不到搜索路径。")
        cutoff = False
        items = [(p, False, None)] if p.is_file() else self._walk([p], 15)
        found = []
        deadline = time.monotonic() + 9
        needle = query.casefold()
        inspected = 0
        for item in items:
            if item is None or len(found) >= 60 or self.cancelled():
                cutoff = True
                break
            target, d, _ = item
            if d:
                continue
            try:
                if target.stat().st_size > 6000000 and target != p:
                    cutoff = True
                    continue
                with target.open("rb") as f:
                    enc = text_encoding(f.read(4096))
                    if not enc:
                        continue
                    f.seek(0)
                    with io.TextIOWrapper(f, encoding=enc, errors="replace") as stream:
                        inspected += 1
                        for match in self._matches(stream, needle, deadline):
                            if match is None:
                                cutoff = True
                                break
                            line, text = match
                            found.append(dict(path=self.rel(target), line=line, text=text))
                            if len(found) >= 60:
                                cutoff = True
                                break
            except OSError:
                continue
        return dict(matches=found, truncated=cutoff, checked=inspected)
