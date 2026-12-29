"""Engine selection and failover tests; no hardware, model, or network required."""

import asyncio
import io
import subprocess
from unittest.mock import AsyncMock

import httpx
import pytest

from harness import inference
from harness.acceleration import Device, MIB, Offload, VULKAN_MODULE, choose_device, parse_devices
from harness.common import Problem
from harness.inference import Engine, Prediction, TooLong
from harness.service import DEFAULTS, Service, settings
from harness.store import Store

IGPU = Device("Vulkan0", "Intel(R) UHD Graphics", 8054, 7395, True)
DGPU = Device("Vulkan1", "AMD Radeon RX 7600", 8192, 5200, False)
MODEL = {"id": "sample", "stamp": "stamp", "bytes": 1040 * MIB, "path": "a model.gguf"}
RAW = b"""0.00.21 D ggml_vulkan: 0 = Intel(R) UHD Graphics (Intel Corporation) | uma: 1 | rebar: 1 | fp16: 1
0.00.22 D ggml_vulkan: 1 = AMD Radeon RX 7600 (RADV) | uma: 0 | rebar: 1
Available devices:
  Vulkan0: Intel(R) UHD Graphics (8054 MiB, 7395 MiB free)
  Vulkan1: AMD Radeon RX 7600 (8192 MiB, 5200 MiB free)
  Vulkan2: llvmpipe (LLVM 20.1.2, 256 bits) (18386 MiB, 17200 MiB free)
  Vulkan3: SwiftShader Device (Subzero) (16384 MiB, 16384 MiB free)
  Vulkan4: Microsoft Basic Render Driver (16384 MiB, 16384 MiB free)
  Vulkan5: CPU (16384 MiB, 16384 MiB free)
  Vulkan6: NVIDIA (0 MiB, 0 MiB free)
  RPC0: ignored (12000 MiB, 11000 MiB free)
  Vulkan7 --help: not an id (10485 MiB, 9500 MiB free)
"""
LAYERS = b"0.01.825.861 I load_tensors: offloaded 13/29 layers to GPU\n"
BUFFER = b"0.01.825.871 I load_tensors:      Vulkan1 model buffer size =   934.69 MiB\n"


def test_probe_labels_and_untrusted_lines():
    assert parse_devices(RAW.replace(b"\n", b"\r\n")) == [IGPU, DGPU]
    assert not parse_devices(b"Available devices:\n  (none)\n")
    assert not parse_devices(b"Vulkan0: ...\n -ngl all\n")


def test_multi_gpu_and_low_memory():
    assert choose_device([IGPU, DGPU], MODEL["bytes"], 4000 * MIB) == (DGPU, "")
    large = Device("Vulkan2", "NVIDIA RTX", 16384, 12000, False)
    assert choose_device([DGPU, large], MODEL["bytes"], 800 * MIB) == (large, "")
    assert choose_device([IGPU], MODEL["bytes"], 3000 * MIB)[0] == IGPU
    assert choose_device([IGPU], MODEL["bytes"], 1200 * MIB)[0] is None
    assert choose_device([Device("Vulkan0", "GPU", 2048, 120, False)], MODEL["bytes"], 4000 * MIB)[0] is None
    assert choose_device([], MODEL["bytes"], 4000 * MIB)[0] is None
    assert choose_device([IGPU], 2382 * MIB, 2965 * MIB)[0] is None
    assert choose_device([IGPU], 2382 * MIB, 3600 * MIB)[0] == IGPU
    # VRAM smaller than total model size still permits partial offload.
    assert choose_device([DGPU], 8000 * MIB, 9000 * MIB)[0] == DGPU


@pytest.mark.parametrize(
    "log,expected",
    [
        (LAYERS + BUFFER, True),
        (BUFFER + LAYERS, True),
        (LAYERS, False),
        (BUFFER, False),
        (LAYERS.replace(b"13/", b"0/") + BUFFER, False),
        (LAYERS.replace(b"13/", b"30/") + BUFFER, False),
        (LAYERS + BUFFER.replace(b"Vulkan1", b"Vulkan0"), False),
        (LAYERS + BUFFER.replace(b"934.69", b"0.00"), False),
    ],
)
def test_requires_both_actual_layer_and_buffer_allocation(log, expected):
    info = Offload(DGPU)
    pipe = io.BytesIO(log + b"private prompt\n" * 1000)
    info.drain(pipe)
    assert pipe.closed
    assert info.confirmed.is_set() is expected
    assert "private prompt" not in repr(vars(info))


def test_device_settings_are_closed_choices():
    assert DEFAULTS["acceleration"] == "auto"
    assert settings(DEFAULTS, {"acceleration": "cpu"})["acceleration"] == "cpu"
    for value in (True, None, [], "Vulkan0", "../../plugin.dll", "--device none"):
        with pytest.raises(Problem):
            settings(DEFAULTS, {"acceleration": value})


@pytest.mark.asyncio
async def test_settings_migrate_and_unload(tmp_path):
    folder = tmp_path / "home"
    old = Store(folder)
    old.put("prefs", dict(ctx=8192, acceleration="old-setting"))
    old.close()
    service = Service(folder, tmp_path / "models", tmp_path / "workspace")
    try:
        assert service.prefs["acceleration"] == "auto" and service.prefs["ctx"] == 8192
        service.engine.close = AsyncMock()
        await service.api("prefs", dict(acceleration="cpu"))
        service.engine.close.assert_awaited_once()
        await service.api("prefs", dict(acceleration="cpu"))
        service.engine.close.assert_awaited_once()
        assert service.db.get("prefs")["acceleration"] == "cpu"
    finally:
        await service.close()


class Stub:
    def __init__(self, stderr=b"", code=None):
        self.returncode = code
        self.stderr = io.BytesIO(stderr)

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = 0

    def wait(self, *_):
        return self.returncode


@pytest.fixture
def rig(monkeypatch, tmp_path):
    engine = Engine()
    engine.runtime = tmp_path / engine.runtime.name
    engine.runtime.touch()
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    (tmp_path / "System32").mkdir()
    (tmp_path / "System32/vulkan-1.dll").touch()
    plugin = engine.runtime.parent / VULKAN_MODULE
    plugin.parent.mkdir()
    plugin.touch()
    monkeypatch.setattr(inference, "inspect_model", lambda *a, **kw: MODEL)
    monkeypatch.setattr(inference, "memory", lambda: dict(free=10000 * MIB))
    calls = []

    def spawn(cmd, token, *, gpu=False, probe=False):
        calls.append((cmd, token, gpu, probe))
        if probe:
            engine.proc = Stub(code=0)
            engine.proc.communicate = lambda timeout: (RAW, None)
        else:
            engine.proc = Stub(LAYERS + BUFFER)

    engine.spawn = spawn
    client_cls = httpx.AsyncClient

    def client(**kwargs):
        def handle(request):
            assert request.url.host == "127.0.0.1"
            assert request.headers["Authorization"] == "Bearer " + calls[-1][1]
            return httpx.Response(200, json={"data": [{"id": "sample"}]})

        return client_cls(transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    return engine, calls, plugin


@pytest.mark.asyncio
async def test_auto_confirmed_partial_gpu_and_cpu_override(rig):
    engine, calls, _ = rig
    try:
        await engine.load(MODEL, DEFAULTS)
        status = engine.status()
        assert status["backend"] == "vulkan" and status["device"] == DGPU.name
        assert status["layers"] == 13 and status["layerTotal"] == 29
        assert len(calls) == 2 and calls[0][3] and not calls[0][1]
        cmd, token, gpu, _ = calls[1]
        assert gpu and token and token not in cmd
        for option, value in (
            ("-ngl", "auto"),
            ("--device", "Vulkan1"),
            ("--fit", "on"),
            ("--fit-ctx", "4096"),
        ):
            assert cmd[cmd.index(option) + 1] == value
        await engine.load(MODEL, DEFAULTS)
        assert len(calls) == 2
        old = engine.proc
        await engine.load(MODEL, dict(DEFAULTS, acceleration="cpu"))
        assert old.poll() is not None
        assert len(calls) == 3 and calls[-1][2:] == (False, False)
        cmd = calls[-1][0]
        assert cmd[cmd.index("-ngl") + 1] == "0" and cmd[cmd.index("--device") + 1] == "none"
        assert "--log-disable" in cmd
        assert engine.status()["backend"] == "cpu" and not engine.status()["device"]
    finally:
        await engine.close()
    assert not engine.status()["ready"] and not engine.status()["backend"] and engine.retry is None


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["missing", "none", "timeout", "crash", "startfail", "silent", "badlibrary"])
async def test_always_has_real_cpu_fallback(rig, case):
    engine, calls, plugin = rig
    orig = engine.spawn

    def spawn(*args, **kwargs):
        orig(*args, **kwargs)
        if kwargs.get("probe"):
            if case == "timeout":

                def timeout(**kw):
                    raise subprocess.TimeoutExpired("probe", kw["timeout"])

                engine.proc.communicate = timeout
            if case == "none":
                engine.proc.communicate = lambda timeout: (b"(none)", None)
            if case == "crash":
                engine.proc.returncode = 22
            if case == "badlibrary":
                raise OSError("failed to load")
        elif kwargs.get("gpu"):
            if case == "startfail":
                engine.proc.returncode = 88
            if case == "silent":
                engine.proc.stderr = io.BytesIO(b"offloading 0 layers\n")

    engine.spawn = spawn
    if case == "missing":
        plugin.unlink()
    try:
        await engine.load(MODEL, DEFAULTS)
        result = engine.status()
        assert result["ready"] and result["backend"] == "cpu" and result["reason"]
        assert result["layers"] == 0 and not result["device"] and not result["loading"]
        assert calls[-1][2:] == (False, False)
        if case == "missing":
            assert len(calls) == 1
        if case in ("startfail", "silent"):
            assert calls[-1][1] != calls[-2][1]
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_cancel_never_triggers_a_cpu_restart(rig):
    engine, calls, _ = rig

    async def cancel(*a, **kw):
        raise asyncio.CancelledError()

    engine._start = cancel
    with pytest.raises(asyncio.CancelledError):
        await engine.load(MODEL, DEFAULTS)
    assert len(calls) == 1 and not engine.status()["loading"] and engine.proc is None


@pytest.mark.asyncio
async def test_modified_model_rejected_before_driver_probe(rig):
    engine, calls, _ = rig
    with pytest.raises(Problem, match="文件已改变"):
        await engine.load(dict(MODEL, stamp="changed"), DEFAULTS)
    assert not calls


@pytest.mark.asyncio
async def test_recover_once_and_keep_cpu_for_same_model(rig):
    engine, calls, _ = rig
    try:
        await engine.load(MODEL, DEFAULTS)
        engine.proc.terminate()
        cpu_result = Prediction("answer", 1, 1, 1.0, 1.0)
        impl = engine._predict

        async def predict(*args):
            if engine.placement:
                return await impl(*args)
            return cpu_result

        engine._predict = predict
        assert await engine.generate([]) is cpu_result
        assert engine.status()["backend"] == "cpu"
        assert len(calls) == 3 and engine.retry is None
        await engine.load(MODEL, DEFAULTS)
        assert len(calls) == 3
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_never_relaunch_on_prompt_error(rig):
    engine, calls, _ = rig
    try:
        await engine.load(MODEL, DEFAULTS)
        engine._predict = AsyncMock(side_effect=TooLong("上下文已满"))
        with pytest.raises(TooLong):
            await engine.generate([])
        assert len(calls) == 2
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_exit_between_turns_reuses_cpu_without_probe_loop(rig):
    engine, calls, _ = rig
    try:
        await engine.load(MODEL, DEFAULTS)
        engine.proc.terminate()
        await engine.load(MODEL, DEFAULTS)
        assert engine.status()["backend"] == "cpu"
        assert len(calls) == 3 and calls[-1][2:] == (False, False)
    finally:
        await engine.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("breakage", ["partial", "truncated", "disconnect", "lost", "server"])
async def test_interrupted_stream_retries_only_generation(rig, monkeypatch, breakage):
    engine, calls, _ = rig
    seen = []

    async def stream(client, method, url, **kwargs):
        seen.append(kwargs["json"]["messages"])
        if len(seen) == 1:
            if breakage == "disconnect":
                raise httpx.ReadError("closed")
            if breakage == "server":
                return httpx.Response(500, json={"error": {"message": "device lost"}})
            if breakage == "lost":
                return httpx.Response(200, content=b'data: {"error":"device lost"}\n')
            if breakage == "truncated":
                return httpx.Response(200, content=b'data: {"choices":')
            return httpx.Response(200, content=b'data: {"choices":[{"delta":{"content":"half"}}]}\n')
        return httpx.Response(
            200,
            content=b'data: {"choices":[{"delta":{"content":"fresh"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n',
        )

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def send(*args, **kwargs):
        yield await stream(*args, **kwargs)

    log = []
    try:
        await engine.load(MODEL, DEFAULTS)
        monkeypatch.setattr(type(engine.client), "stream", send)
        question = [dict(role="user", content="hello")]
        result = await engine.generate(question, on_text=log.append)
        assert seen == [question, question] and len(calls) == 3
        assert result.text == "fresh" and log[-1] == "fresh"
        assert engine.status()["backend"] == "cpu"
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_double_failure_no_loop_and_no_orphan(rig):
    engine, calls, _ = rig
    orig = engine.spawn

    def spawn(*args, **kwargs):
        orig(*args, **kwargs)
        if not kwargs.get("probe"):
            engine.proc.returncode = 32

    engine.spawn = spawn
    with pytest.raises(Problem, match="引擎代码"):
        await engine.load(MODEL, DEFAULTS)
    assert len(calls) == 3
    assert engine.proc is None and engine.client is None and not engine.status()["loading"]


@pytest.mark.asyncio
async def test_cli_never_interprets_user_strings_as_gpu_settings(rig):
    engine, calls, _ = rig
    try:
        await engine.load(MODEL, dict(DEFAULTS, acceleration="--list-devices"))
        assert len(calls) == 1 and not calls[0][2] and "--list-devices" not in calls[0][0]
    finally:
        await engine.close()
