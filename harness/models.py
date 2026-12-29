"""Bounded GGUF inspection without importing model code or deserializing Python objects."""

from __future__ import annotations

import ctypes
import hashlib
import math
import os
import re
import struct
import sys
from pathlib import Path

from .common import ROOT, Problem, clip

BASE = Path(sys.executable).parent if getattr(sys, "frozen", False) else ROOT
MODEL_DIR = (BASE) / "models"
MODEL_LIMITS = (4, 8, 14, 32, 70, 0)


def exceeds_limit(weights, limit):
    # Qwen3-4B has ~4.02B weights. Check the advertised model size separately.
    return bool(limit and weights > (limit + 0.05) * 1_000_000_000)


SIZE_TYPES = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}
QUANT = {
    0: "F32",
    1: "F16",
    2: "Q4_0",
    3: "Q4_1",
    7: "Q8_0",
    8: "Q5_0",
    9: "Q5_1",
    10: "Q2_K",
    11: "Q3_K_S",
    12: "Q3_K_M",
    13: "Q3_K_L",
    14: "Q4_K_S",
    15: "Q4_K_M",
    16: "Q5_K_S",
    17: "Q5_K_M",
    18: "Q6_K",
    32: "BF16",
}


class _MemoryStats(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
        (k, ctypes.c_ulonglong) for k in ("total", "avail", "totalPF", "availPF", "totalV", "availV", "availEX")
    ]


def memory():

    stats = _MemoryStats()
    stats.size = ctypes.sizeof(_MemoryStats)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stats))
    return dict(total=stats.total, free=stats.avail, threads=os.cpu_count() or 4)


class Header:
    def __init__(self, fp, size):
        self.fp, self.end = fp, min(size, 256 * 1024 * 1024)

    def take(self, n):
        if n > self.end - self.fp.tell() or n < 0:
            raise Problem("GGUF 文件头异常或下载不完整。")
        data = self.fp.read(n)
        if len(data) != n:
            raise Problem("GGUF 文件头不完整。")
        return data

    def num(self, fmt):
        return struct.unpack("<" + fmt, self.take(struct.calcsize("<" + fmt)))[0]

    def skip(self, n):
        if n > self.end - self.fp.tell():
            raise Problem("GGUF 元数据长度异常。")
        self.fp.seek(n, 1)

    def string(self, read=True):
        n = self.num("Q")
        if not read or n > 10000:
            self.skip(n)
            return ""
        return self.take(n).decode("utf8", "replace")

    def skip_strings(self, count):
        # Tokenizers can have hundreds of thousands of short strings. Walk the
        # length prefixes in bounded blocks without seeking for every token.
        pos = self.fp.tell()
        end = self.end
        unpack = struct.Struct("<Q").unpack_from
        while count:
            if end - pos < 8 * count:
                raise Problem("GGUF 字符串数组不完整。")
            block = self.fp.read(min(256 * 1024, end - pos))
            if len(block) < 8:
                raise Problem("GGUF 文件头不完整。")
            offset = 0
            while count and offset + 8 <= len(block):
                offset += 8 + unpack(block, offset)[0]
                count -= 1
            pos += offset
            if pos > end:
                raise Problem("GGUF 元数据长度异常。")
            self.fp.seek(pos)

    def value(self, t):
        if t in SIZE_TYPES:
            return self.num(SIZE_TYPES[t])
        if t == 8:
            return self.string()
        if t == 9:
            kind, count = self.num("I"), self.num("Q")
            if count > 4000000:
                raise Problem("GGUF 数组过长。")
            if kind == 8:
                self.skip_strings(count)
            elif kind in SIZE_TYPES:
                self.skip(count * struct.calcsize("<" + SIZE_TYPES[kind]))
            else:
                raise Problem("不支持嵌套 GGUF 数组。")
            return None
        raise Problem("未知的 GGUF 元数据类型。")

    def parse(self):
        if self.take(4) != b"GGUF" or self.num("I") not in (2, 3):
            raise Problem("请选择完整的 GGUF v2/v3 单文件模型。")
        nt, nk = self.num("Q"), self.num("Q")
        if nt < 1 or nt > 100000 or nk > 40000:
            raise Problem("无法识别模型中的张量或元数据。")
        meta = {}
        for _ in range(nk):
            key = self.string()
            meta[key] = self.value(self.num("I"))
        weights = 0
        last = 0
        for _ in range(nt):
            self.string(False)
            dims = self.num("I")
            if not 1 <= dims <= 4:
                raise Problem("不支持的 GGUF 张量维度。")
            weights += math.prod(self.num("Q") for _ in range(dims))
            self.num("I")
            last = max(last, self.num("Q"))
        return meta, weights, self.fp.tell() + last


def _revision(st):
    return hashlib.sha256(
        f"{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}:{st.st_ctime_ns}:{st.st_nlink}".encode()
    ).hexdigest()


def inspect_model(raw, projector=False, *, limit=4, _cache=None):
    path = Path(raw)
    if path.suffix.lower() != ".gguf":
        raise Problem("仅支持 .gguf 文件。请在 Hugging Face 选择 GGUF 量化版，不能直接加载 .safetensors。")
    if not path.is_absolute() or str(path).startswith("\\\\") or path.is_symlink() or not path.is_file():
        raise Problem("请选择本机可访问的模型文件。")
    path = path.resolve()
    if str(path).startswith("\\\\"):
        raise Problem("请先将模型复制到本机。")
    st = path.stat()
    revision = _revision(st)
    # Cache presentation metadata only. Loading and deleting always re-parse.
    key = (path, revision, projector, limit)
    if _cache is not None and key in _cache:
        return _cache[key].copy()
    with path.open("rb") as file:
        meta, count, minimum = Header(file, st.st_size).parse()
    if _revision(path.stat()) != revision:
        raise Problem("读取期间模型文件发生变化，请刷新模型库。")
    if meta.get("split.count", 1) != 1 or re.search(r"-\d{5}-of-\d{5}\.gguf$", path.name, re.I):
        raise Problem("请选择未拆分的单文件 GGUF。")
    if minimum >= st.st_size or st.st_size < max(1024, count // 8):
        raise Problem("模型数据不完整，请检查下载进度与校验值。")
    arch = meta.get("general.architecture")
    if (
        not isinstance(arch, str)
        or not arch
        or (arch == "clip" or path.name.lower().startswith("mmproj")) != projector
    ):
        raise Problem(
            "请选择配套的视觉投影文件。" if projector else "请选择主模型，不能把视觉投影当成语言模型。"
        )
    if count < 1:
        raise Problem("未找到有效的模型权重。")
    if not projector and exceeds_limit(count, limit):
        raise Problem(f"此模型约 {count / 1e9:.2f}B，超过设置中的 {limit}B 上限。")
    if projector and count > 1_000_000_000:
        raise Problem("视觉投影文件过大。")
    label = str(meta.get("general.size_label", ""))
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?[BM]", label, re.I):
        label = ""
    if label and not projector and limit:
        scale = 1 if label[-1].lower() == "b" else 0.001
        if float(label[:-1]) * scale > limit:
            raise Problem(f"模型标注容量超过 {limit}B。")
    q = QUANT.get(meta.get("general.file_type"), "GGUF")
    name = str(meta.get("general.name") or path.stem)
    if re.fullmatch(r"unsloth[_-]gguf[_-][a-z0-9]+", name, re.I):
        # Some converters put a random temporary identifier in general.name.
        name = re.sub(r"[-_.](?:I?Q[0-9][a-z0-9_]*|B?F(?:16|32))$", "", path.stem, flags=re.I) or path.stem
    advertised = re.search(r"(?<![\d.])(\d+(?:\.\d+)?[bm])\b", name, re.I)
    if advertised:
        label = advertised.group(1).upper()
    if not projector and limit:
        for identity in (name, path.stem):
            for value, unit in re.findall(r"(?<![\w.])(\d+(?:\.\d+)?)([bm])(?:\b|_)", identity, re.I):
                if float(value) > (limit if unit.lower() == "b" else limit * 1000):
                    raise Problem(f"模型名称标注容量超过 {limit}B，请选择较小的模型。")
    item = dict(
        id=hashlib.sha256(os.fsencode(str(path).lower())).hexdigest()[:24],
        path=str(path),
        name=clip(name, 90),
        arch=arch,
        label=label,
        params=count,
        bytes=st.st_size,
        stamp=str(st.st_mtime_ns),
        revision=revision,
        links=st.st_nlink,
        quant=q,
        context=int(meta.get(arch + ".context_length", 0) or 0),
        vision=False,
        template="tokenizer.chat_template" in meta,
    )
    if _cache is not None:
        _cache[key] = item.copy()
    return item


class Library:
    def __init__(self, store, folder=MODEL_DIR, limit=4):
        self.store, self.folder = store, folder
        self.limit = limit
        self._cache = {}
        self.items = []
        self.errors = []
        self.scan()

    @property
    def selected(self):
        ident = self.store.get("model")
        return next((i for i in self.items if i["id"] == ident), None)

    def project_link(self, item):
        """Only recognize the exact source/portable pair created by scripts/package.py."""
        path = Path(item["path"])
        app = self.folder.parent
        if (
            item["links"] < 2
            or path.parent != self.folder
            or self.folder.name != "models"
            or app.name != "AgentHarness"
            or app.parent.name != "release"
        ):
            return None
        project = app.parent.parent
        other = project / "models" / path.name
        try:
            if (
                (project / "AgentHarness.spec").is_file()
                and other.resolve(strict=True) == other
                and other.samefile(path)
            ):
                return str(other)
        except (OSError, RuntimeError):
            pass
        return None

    def scan(self):
        paths = self.store.get("files", [])
        hidden = self.store.get("hidden", [])
        if self.folder.is_dir():
            paths.extend(
                str(x)
                for x in sorted(self.folder.glob("*.gguf", case_sensitive=False))
                if not x.name.lower().startswith("mmproj") and str(x) not in hidden
            )
        self.items = []
        self.errors = []
        seen = set()
        active = set()
        for raw in dict.fromkeys(paths):
            try:
                item = inspect_model(raw, limit=self.limit, _cache=self._cache)
                item["projectLink"] = self.project_link(item)
                item["external"] = Path(item["path"]).parent != self.folder
                mm = self.store.get("mm:" + item["id"])
                if mm:
                    try:
                        aux = inspect_model(mm, True, limit=self.limit, _cache=self._cache)
                    except (OSError, Problem, ValueError, TypeError):
                        # A removable drive may be temporarily absent. Keep the binding.
                        item["missingProjector"] = str(mm)
                    else:
                        active.add((aux["id"], aux["revision"]))
                        item.update(vision=True, mm=aux["path"], mmRevision=aux["revision"])
                if item["id"] not in seen:
                    self.items.append(item)
                    seen.add(item["id"])
            except (OSError, Problem, ValueError, TypeError) as e:
                self.errors.append({"path": raw, "error": str(e)})
        active.update((m["id"], m["revision"]) for m in self.items)
        self._cache = {
            key: item
            for key, item in self._cache.items()
            if key[3] == self.limit and (item["id"], item["revision"]) in active
        }
        if self.items and not self.selected:
            default = next(
                (i for i in self.items if i["name"].lower() == "qwen3-4b-instruct-2507"), self.items[0]
            )
            self.store.put("model", default["id"])
        elif not self.items and self.store.get("model"):
            self.store.put("model", "")

    def add(self, raw):
        item = inspect_model(raw, limit=self.limit, _cache=self._cache)
        self.store.put("files", list(dict.fromkeys(self.store.get("files", []) + [item["path"]])))
        self.store.put("model", item["id"])
        self.scan()

    def remove(self, raw):
        self.store.put("files", [x for x in self.store.get("files", []) if x != raw])
        if Path(raw).parent == self.folder:
            self.store.put("hidden", list(dict.fromkeys(self.store.get("hidden", []) + [raw])))
        self.scan()

    def deletion_target(self, data):
        item = next((i for i in self.items if i["id"] == data.get("id")), None)
        if not item or data.get("confirmed") is not True or data.get("revision") != item["revision"]:
            raise Problem("删除请求无效，请刷新模型库后重新确认。")
        if data.get("projectLink") is not None and data["projectLink"] != item["projectLink"]:
            raise Problem("关联文件已变化，请刷新模型库后重新确认。")
        return item

    def delete(self, data):
        # The bridge supplies identity and consent, never an unrestricted unlink path.
        item = self.deletion_target(data)
        path = Path(item["path"])
        try:
            current = inspect_model(path, limit=self.limit)
        except (OSError, Problem, ValueError, TypeError) as e:
            raise Problem("模型文件已变化或无法读取，请刷新模型库后重试。") from e
        if current["path"] != item["path"] or current["revision"] != item["revision"]:
            raise Problem("模型文件已变化，请刷新模型库后重新确认。")
        targets = [path]
        if data.get("projectLink") is not None:
            if self.project_link(current) != item["projectLink"]:
                raise Problem("关联文件已变化，请刷新模型库后重新确认。")
            targets.insert(0, Path(item["projectLink"]))
        deleted = []
        try:
            for target in targets:
                target.unlink()
                deleted.append(target)
        except OSError as e:
            prefix = "项目目录中的硬链接已删除，主文件仍保留。" if deleted else ""
            raise Problem(prefix + "删除失败，请检查文件占用和写入权限，然后刷新模型库。") from e
        finally:
            if deleted:
                for key in ("files", "hidden"):
                    self.store.put(key, [p for p in self.store.get(key, []) if Path(p) not in deleted])
                for model in self.items:
                    if Path(model["path"]) in deleted:
                        self.store.put("mm:" + model["id"], "")
                self.scan()

    def projector(self, raw):
        if not self.selected:
            raise Problem("请先选择主模型。")
        self.store.put(
            "mm:" + self.selected["id"],
            inspect_model(raw, True, limit=self.limit, _cache=self._cache)["path"] if raw else "",
        )
        self.scan()
