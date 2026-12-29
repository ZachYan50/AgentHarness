"""Ground explicit, multi-file requests in source paths and successful tool results."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import PurePosixPath
import re


def path_key(raw):
    return raw.replace("\\", "/").casefold()


# Only constrain unambiguous, delimited paths. Fall back to discovery for prose and ambiguous names.
_NAME = re.compile(
    r"""(?:^|[\s，,、：:「“《'"\x60（(\[])([a-zA-Z0-9_\u3400-\u9fff-]+(?:[./\\][a-zA-Z0-9_\u3400-\u9fff-]+)*\.[a-zA-Z0-9]{1,9})(?![a-zA-Z0-9])"""
)
_TEXT = {
    ".txt",
    ".md",
    ".rst",
    ".yaml",
    ".yml",
    ".json",
    ".log",
    ".html",
    ".xml",
    ".ini",
    ".toml",
    ".docx",
    ".pptx",
    ".pdf",
    ".csv",
    ".tsv",
}
_SHEETS = {".xlsx", ".csv", ".tsv"}


def paths_in(request: str, target: str = "") -> list[str]:
    names = []
    request = re.sub(r"https?://[^\s，。]+", "", request)
    for phrase in re.split("[，,。；;\n]", request):
        if re.match(
            r"\s*(?:保留|略过|排除|忽略|别动|不(?:移动|动|包含|处理|要动|要移动)|跳过|除去|除了)", phrase
        ):
            continue
        phrase = re.sub(
            r"^(?:请|帮我|把|将|从|请把|请将)?(?:读取|阅读|打开|查看|汇总|合并|统计|根据|整理|移动|分析|把|将)\s*",
            " ",
            phrase.strip(),
        )
        for item in _NAME.findall(phrase):
            path = item.replace("\\", "/")
            if path_key(path) != path_key(target) and len(path) <= 220 and path not in names:
                names.append(path)
    return names


def single_sheet(request, target):
    names = [n for n in paths_in(request, target) if PurePosixPath(n).suffix.lower() in _SHEETS]
    return names[0] if len(names) == 1 else ""


@dataclass
class FileChecklist:
    tool: str
    paths: list[str]
    folder: str = ""
    done: set[str] = field(default_factory=set)

    @classmethod
    def build(cls, request, target, tools, move, read):
        names = paths_in(request, target)
        if not 2 <= len(names) <= 30:
            return None
        if (
            move
            and "move_file" in tools
            and not target
            and not re.search(r"重命名|改名|替换|分别移动到|改为", request)
        ):
            dest = re.search(
                r"(?:移动到|移至|移入|移动至|放到|放入|归档到|移动进|挪到)\s*[「“《\x60]?([\w./\\-]{1,120}?)(?:[」”》\x60]|\s|(?:文件夹|目录)|[，。,]|$)",
                request,
            )
            if dest:
                folder = dest.group(1).replace("\\", "/").rstrip("/")
                if (
                    folder
                    and not folder.startswith((".", "/"))
                    and ".." not in folder.split("/")
                    and not PurePosixPath(folder).suffix
                ):
                    return cls("move_file", names, folder)
        if (
            read
            and not move
            and "read_text" in tools
            and all(PurePosixPath(name).suffix.lower() in _TEXT for name in names)
        ):
            return cls("read_text", names)
        return None

    @property
    def remaining(self):
        return [name for name in self.paths if name not in self.done]

    def next_args(self):
        remaining = self.remaining
        return self.arguments(remaining[0]) if remaining else {}

    def arguments(self, name):
        args = {"path": name}
        if self.tool == "move_file":
            args["destination"] = f"{self.folder}/{PurePosixPath(name).name}"
        return args

    def record(self, tool, args):
        if tool != self.tool or not self.remaining:
            return
        current = self.next_args()
        if all(path_key(str(args.get(k, ""))) == path_key(value) for k, value in current.items()):
            self.done.add(current["path"])

    def guide(self):
        if not self.remaining:
            return ""
        purpose = "移入 " + self.folder + " 并保持原名" if self.tool == "move_file" else "读取原文"
        return (
            f"已核实 {len(self.done)}/{len(self.paths)} 项。接下来用 {self.tool} "
            + self.remaining[0]
            + "，"
            + purpose
            + "。完成所有文件之前不能结束。"
        )


def exact_move(question, paths, target):
    """Require the whole instruction to name the exact move, without a condition."""
    if not paths or not target:
        return False
    text = re.sub(r"""[\s「」“”《》"'\x60]""", "", question.replace("\\", "/"))
    if match := re.search(r"[，,]保留(.{1,150})在原处[。.]?$", text):
        if any(path_key(p) in path_key(match[1]) for p in paths):
            return False
        if not re.fullmatch(r"[\w./-]+\.[A-Za-z0-9]{1,9}", match[1]):
            return False
        text = text[: match.start()]
    sources = r"(?:和|与|、|,|，|以及|及)".join(re.escape(p.replace("\\", "/")) for p in paths)
    destination = re.escape(target.replace("\\", "/"))
    return bool(
        re.fullmatch(
            r"(?:请|请帮我|帮我)?(?:把|将)?(?:工作区(?:里的|内的|的)?)?"
            + sources
            + r"(?:都|全部|一起)?(?:移动到|移动至|移到|移至|移入|放到|放入|归档到|移动进|挪到|重命名为|改名为)"
            + destination
            + r"(?:文件夹|目录)?(?:[，,]?(?:保持原名|保留原名|保留内容|不要改动别的文件|不要改名))*[。.！!]?",
            text,
        )
    )
