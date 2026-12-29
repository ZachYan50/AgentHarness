"""Optional Vulkan on top of the unchanged CPU runtime. Never load a GPU driver into the UI."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import threading


MIB = 1024 * 1024
VULKAN_MODULE = Path("vulkan") / ("ggml-vulkan.dll")
GPU_ENV = {"GGML_BACKEND_PATH": VULKAN_MODULE.as_posix()}
# Only consume the named Vulkan entries from this build's device listing, not other
# log messages (or paths). UMA devices report a budget shared with system RAM.
_DEVICE = re.compile(r"^\s*(Vulkan\d{1,3}):\s+(.{1,256}?)\s+\((\d{1,9}) MiB, (\d{1,9}) MiB free\)\s*$")
_UMA = re.compile(r"ggml_vulkan:\s+\d+ = (.+?) \| uma: ([01])\b")
_SOFTWARE = re.compile(
    r"llvmpipe|lavapipe|swiftshader|softpipe|software rasterizer|microsoft basic render|"
    r"microsoft basic display|\bwarp\b|\bcpu\b",
    re.I,
)


@dataclass(frozen=True)
class Device:
    id: str
    name: str
    total: int
    free: int
    shared: bool

    @property
    def reserve(self):
        return max(384, min(1024, self.total // 8))

    def args(self, ctx):
        # Leave the layer count automatic so llama.cpp can place some layers on
        # CPU when VRAM is scarce. Never silently shrink the requested context.
        return [
            "--device",
            self.id,
            "-ngl",
            "auto",
            "--fit",
            "on",
            "--fit-ctx",
            str(ctx),
            "--fit-target",
            str(self.reserve),
            "--warmup",
            "-lv",
            "4",
        ]


def parse_devices(raw: bytes) -> list[Device]:
    lines = raw.decode("utf-8", "replace").splitlines()
    uma = [(m[1], m[2] == "1") for line in lines if (m := _UMA.search(line))]
    devices = {}
    for line in lines:
        match = _DEVICE.fullmatch(line)
        if not match:
            continue
        ident, name, total, free = match.groups()
        if not name.isprintable() or _SOFTWARE.search(name) or not int(total):
            continue
        shared = next((value for label, value in uma if label.startswith(name + " (") or label == name), False)
        devices[ident] = Device(ident, name, int(total), min(int(total), int(free)), shared)
    return list(devices.values())


def choose_device(devices: list[Device], model_bytes: int, free_memory: int):
    """Prefer dedicated GPUs, then larger free budgets. Avoid overcommitting shared RAM."""
    if not devices:
        return None, "未检测到可用的 Vulkan 显卡"
    candidates = [
        card
        for card in devices
        if card.free >= card.reserve + 128 and (not card.shared or free_memory >= model_bytes + 1024 * MIB)
    ]
    if not candidates:
        if any(card.shared and card.free >= card.reserve + 128 for card in devices):
            return None, "核显共享内存紧张，已为系统预留空间"
        return None, "可用显存不足"
    return max(candidates, key=lambda card: (not card.shared, card.free, card.total)), ""


class Offload:
    """Keep only numeric proof of tensor placement. Never save server output or prompts."""

    def __init__(self, device: Device):
        self.device = device
        self.layers = 0
        self.total = 0
        self.buffer = False
        self.confirmed = threading.Event()
        self._finished = threading.Event()

    def consume(self, line):
        if self._finished.is_set():
            return
        if m := re.search(rb"load_tensors:\s+offloaded (\d{1,6})/(\d{1,6}) layers to GPU\b", line):
            self.layers, self.total = int(m[1]), int(m[2])
        if m := re.search(rb"load_tensors:\s+(Vulkan\d+) model buffer size\s*=\s*(\d+(?:\.\d+)?) MiB", line):
            if m[1] == self.device.id.encode() and float(m[2]) > 0:
                self.buffer = True
        if self.buffer and 0 < self.layers <= self.total:
            self.confirmed.set()
            self._finished.set()

    def drain(self, pipe):
        # A full pipe can block llama-server even after it is ready. Discard
        # subsequent output in bounded chunks, including on cancelled loads.
        with pipe:
            try:
                while not self._finished.is_set():
                    line = pipe.readline(4096)
                    if not line:
                        return
                    self.consume(line)
                while pipe.read(32768):
                    pass
            except OSError:
                pass
