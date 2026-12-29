"""Private, offline llama.cpp process. One model, one slot, no install or persistent service."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import threading
import time

import httpx

from .common import ROOT, Problem, clip
from .acceleration import GPU_ENV, VULKAN_MODULE, Offload, choose_device, parse_devices
from .models import inspect_model, memory


@dataclass
class Prediction:
    text: str
    inputs: int
    outputs: int
    speed: float
    elapsed: float
    truncated: bool = False


class TooLong(Problem):
    pass


class _DeviceError(Problem):
    """A GPU start/transport failure. Never retry ordinary prompt or template errors."""


class Engine:
    def __init__(self):
        self.proc = self.job = self.client = self.loaded = None
        self.since = 0
        self.ready = False
        self.runtime = ROOT / "runtime" / ("llama-server.exe")
        self.lock = asyncio.Lock()
        self.last_use = 0
        self.config = None
        self.phase = ""
        self.reason = ""
        self.placement = None
        self.retry = None

    def status(self):
        running = self.proc is not None and self.proc.poll() is None
        return dict(
            available=self.runtime.exists(),
            ready=running and self.ready,
            loaded=self.loaded if running else None,
            loading=bool(self.phase) or (running and not self.ready),
            since=self.since,
            phase=self.phase,
            backend=("vulkan" if self.placement else "cpu") if running and self.ready else None,
            device=self.placement.device.name if self.placement and running else "",
            shared=self.placement.device.shared if self.placement and running else False,
            layers=self.placement.layers if self.placement and running and self.ready else 0,
            layerTotal=self.placement.total if self.placement and running and self.ready else 0,
            reason=self.reason if running or self.phase else "",
        )

    def terminate(self):
        if self.job is not None:
            self.job.Close()
            self.job = None
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except OSError:
                pass
        self.ready = False
        self.loaded = None

    async def close(self):
        self.phase = self.reason = ""
        self.retry = self.config = None
        await self._stop()

    async def _stop(self):
        self.placement = None
        self.terminate()
        if self.client:
            await self.client.aclose()
        if self.proc:
            try:
                await asyncio.to_thread(self.proc.wait, 3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                await asyncio.to_thread(self.proc.wait)
        self.proc = self.client = None

    def spawn(self, cmd, token, *, gpu=False, probe=False):
        stdout = subprocess.PIPE if probe else subprocess.DEVNULL
        stderr = subprocess.STDOUT if probe else (subprocess.PIPE if gpu else subprocess.DEVNULL)
        import win32api

        try:
            self._spawn_windows(cmd, token, gpu, stdout, stderr)
        except win32api.error as exc:
            # E.g. a broken GPU driver can exit before the job is assigned.
            raise Problem("无法启动受管理的本机推理进程。") from exc

    def _spawn_windows(self, cmd, token, gpu, stdout, stderr):
        import win32job
        import win32api

        self.job = win32job.CreateJobObject(None, "")
        limits = win32job.QueryInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation)
        limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation, limits)
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in {
                "SYSTEMROOT",
                "TEMP",
                "TMP",
                "WINDIR",
                "LOCALAPPDATA",
                "APPDATA",
                "USERPROFILE",
                "PROGRAMDATA",
                "PROCESSOR_ARCHITECTURE",
            }
        }
        env["PATH"] = str(self.runtime.parent) + os.pathsep + str(Path(os.environ["SystemRoot"]) / "System32")
        if token:
            env["LLAMA_API_KEY"] = token
        if gpu:
            env.update(GPU_ENV)
        self.proc = subprocess.Popen(
            cmd,
            env=env,
            cwd=self.runtime.parent,
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
        )
        handle = win32api.OpenProcess(0x101 | 0x400, False, self.proc.pid)
        try:
            win32job.AssignProcessToJobObject(self.job, handle)
        finally:
            handle.Close()

    async def _detect(self):
        # Probe in a short-lived child. A bad ICD must not take down Python or the UI.
        if not (self.runtime.parent / VULKAN_MODULE).is_file():
            return [], "缺少 Vulkan 加速组件"
        if not (Path(os.environ["SystemRoot"]) / "System32/vulkan-1.dll").is_file():
            return [], "系统缺少 Vulkan 驱动"
        try:
            self.spawn([str(self.runtime), "-lv", "5", "--list-devices"], "", gpu=True, probe=True)
            raw, _ = await asyncio.to_thread(self.proc.communicate, timeout=15)
            if self.proc.returncode:
                return [], "显卡驱动检测失败"
            if (
                b"failed to load" in raw.lower()
                and b"vulkan" in raw.lower()
                and b"loaded Vulkan backend" not in raw
            ):
                return [], "无法加载 Vulkan 驱动"
            return parse_devices(raw), ""
        except subprocess.TimeoutExpired:
            return [], "显卡检测超时"
        except (Problem, OSError, subprocess.SubprocessError):
            return [], "显卡检测失败"
        finally:
            await self._stop()

    async def load(self, model, settings):
        if not model:
            raise Problem("请先导入或选择一个 GGUF 模型。")
        async with self.lock:
            config = (
                model["id"],
                model["stamp"],
                model.get("revision"),
                model.get("mm"),
                model.get("mmRevision"),
                settings["ctx"],
                settings["threads"],
                settings.get("acceleration", "auto"),
                settings.get("modelLimit", 4),
            )
            self.last_use = time.monotonic()
            if self.config == config:
                if self.status()["ready"]:
                    return
                if self.retry:
                    await self._recover()
                    return
            await self.close()
            weight_bytes = await self._validate(model, settings)
            self.config = config
            self.since = int(time.time() * 1000)
            try:
                if settings.get("acceleration", "auto") == "auto":
                    self.phase = "检测显卡"
                    devices, error = await self._detect()
                    device, reason = choose_device(devices, weight_bytes, memory()["free"])
                    self.reason = error or reason
                    if device:
                        try:
                            await self._start(model, settings, device)
                        except (OSError, Problem, subprocess.SubprocessError, httpx.HTTPError) as exc:
                            await self._stop()
                            self.reason = (
                                str(exc)
                                if isinstance(exc, _DeviceError)
                                else "显卡加载失败，可能是显存不足或驱动不兼容"
                            )
                        else:
                            self.retry = (
                                dict(model),
                                {k: settings[k] for k in ("threads", "ctx", "modelLimit") if k in settings},
                            )
                            return
                await self._start(model, settings)
            except BaseException:
                await self.close()
                raise
            finally:
                self.phase = ""

    async def _validate(self, model, settings):
        if not self.runtime.is_file():
            raise Problem("找不到内置推理引擎，请恢复完整的应用文件夹。")
        actual = await asyncio.to_thread(inspect_model, model["path"], limit=settings.get("modelLimit", 4))
        if (
            actual["stamp"] != model["stamp"]
            or actual["id"] != model["id"]
            or actual.get("revision") != model.get("revision")
        ):
            raise Problem("模型文件已改变，请刷新本地模型库。")
        weights = actual["bytes"]
        if model.get("mm"):
            projector = await asyncio.to_thread(inspect_model, model["mm"], True)
            if projector["revision"] != model.get("mmRevision"):
                raise Problem("视觉投影文件已改变，请刷新本地模型库。")
            weights += projector["bytes"]
        return weights

    async def _start(self, model, settings, device=None):
        self.phase = "加载到 GPU" if device else ("切换到 CPU" if self.reason else "加载到 CPU")
        token = secrets.token_urlsafe(32)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        threads = str(settings["threads"])
        cmd = [
            str(self.runtime),
            "-m",
            model["path"],
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--offline",
            "--no-ui",
            "--no-ui-mcp-proxy",
            "--parallel",
            "1",
            "-c",
            str(settings["ctx"]),
            "-t",
            threads,
            "-tb",
            threads,
            "--threads-http",
            "3",
            "--no-repack",
            "--poll",
            "0",
            "--poll-batch",
            "0",
            "-b",
            "256",
            "-ub",
            "128",
            "-ctk",
            "q8_0",
            "-ctv",
            "q8_0",
            "-fa",
            "on",
            "--load-mode",
            "mmap",
            "--cache-ram",
            "0",
            "--jinja",
            "--reasoning",
            "off",
            *(
                device.args(settings["ctx"])
                if device
                else ["--no-warmup", "--fit", "off", "--device", "none", "-ngl", "0", "--log-disable"]
            ),
        ]
        cmd.extend(["--mmproj", model["mm"]] if model.get("mm") else ["--no-mmproj"])
        self.loaded = model["id"]
        self.spawn(cmd, token, gpu=bool(device))
        if device:
            self.placement = Offload(device)
            threading.Thread(target=self.placement.drain, args=(self.proc.stderr,), daemon=True).start()
        self.client = httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}",
            trust_env=False,
            headers={"Authorization": "Bearer " + token},
            timeout=httpx.Timeout(200, connect=3),
            follow_redirects=False,
        )
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise Problem(
                    f"模型加载失败（引擎代码 {self.proc.returncode}）。请检查 GGUF 完整性、内存和模型架构。"
                )
            try:
                res = await self.client.get("/v1/models", timeout=2)
                if res.status_code == 200 and res.json().get("data"):
                    if device and not await asyncio.to_thread(self.placement.confirmed.wait, 1.0):
                        raise _DeviceError("没有确认模型层已加载到显卡")
                    self.ready = True
                    self.last_use = time.monotonic()
                    return
                if res.status_code == 401:
                    raise Problem("本机推理进程认证异常，请重试。")
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.25)
        if device:
            raise _DeviceError("显卡加载超时")
        raise Problem("模型加载超时。建议选择较小量化或先释放内存。")

    async def count(self, messages):
        """Count using this model's own tokenizer and chat template when supported."""
        try:
            res = await self.client.post(
                "/apply-template", json={"messages": messages, "add_generation_prompt": True}
            )
            if res.status_code == 200:
                r = await self.client.post(
                    "/tokenize", json={"content": res.json()["prompt"], "parse_special": True}
                )
                return len(r.json()["tokens"])
        except (ValueError, KeyError, httpx.HTTPError):
            pass
        return None

    async def generate(self, messages, *, schema=None, limit=768, on_text=lambda _: None, temperature=0.15):
        try:
            return await self._predict(messages, schema, limit, on_text, temperature)
        except _DeviceError:
            if not self.retry:
                raise
        # Only replay inference, never a tool call or a turn. No partial JSON
        # is exposed to the action dispatcher. Keep CPU for the rest of this load.
        async with self.lock:
            await self._recover()
        return await self._predict(messages, schema, limit, on_text, temperature)

    async def _recover(self):
        if not self.retry:
            raise Problem("模型已卸载，请重新加载。")
        model, settings = self.retry
        self.retry = None
        self.phase = "切换到 CPU"
        try:
            await self._stop()
            await self._validate(model, settings)
            self.reason = "显卡推理中断"
            await self._start(model, settings)
        except BaseException:
            await self.close()
            raise
        finally:
            self.phase = ""

    async def _predict(self, messages, schema, limit, on_text, temperature):
        if not self.status()["ready"]:
            raise _DeviceError("模型未加载或已意外退出，请重新加载。")
        body = {
            "messages": messages,
            "max_tokens": limit,
            "stream": True,
            "stream_options": {"include_usage": True},
            "temperature": temperature,
            "top_p": 0.9,
            "top_k": 30,
            "repeat_penalty": 1.04,
            "cache_prompt": True,
            "chat_template_kwargs": {"enable_thinking": False},
            "seed": 37,
        }
        if schema is not None:
            body["response_format"] = {"type": "json_object", "schema": schema}
        start = time.monotonic()
        info = {}
        timings = {}
        text = ""
        finish = None
        try:
            async with self.client.stream("POST", "/v1/chat/completions", json=body) as res:
                if res.status_code != 200:
                    try:
                        message = json.loads(await res.aread())["error"]["message"]
                    except Exception:
                        message = f"引擎返回 {res.status_code}"
                    if any(s in message.lower() for s in ("context", "too long", "exceed", "n_ctx")):
                        raise TooLong("上下文已满。请缩短输入或在模型设置中增加上下文。")
                    if res.status_code >= 500 or any(
                        x in message.lower() for x in ("vulkan", "out of memory", "device lost")
                    ):
                        raise _DeviceError("推理设备异常，请重载模型。")
                    raise Problem("推理请求失败 · " + clip(message, 260))
                async for line in res.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    if not payload:
                        continue
                    try:
                        part = json.loads(payload)
                    except json.JSONDecodeError as exc:
                        raise _DeviceError("推理连接返回了不完整的数据，请重载模型。") from exc
                    if part.get("error"):
                        if self.retry and (
                            self.proc.poll() is not None
                            or any(
                                x in str(part["error"]).lower()
                                for x in ("vulkan", "out of memory", "device lost")
                            )
                        ):
                            raise _DeviceError("显卡推理中断。")
                        raise Problem("推理中断，未执行不完整的操作。")
                    info = part.get("usage") or info
                    timings = part.get("timings") or timings
                    if part.get("choices"):
                        c = part["choices"][0]
                        finish = c.get("finish_reason") or finish
                        extra = c.get("delta", {}).get("content", "") or ""
                        if extra:
                            text += extra
                            on_text(text)
            if not finish and self.retry:
                raise _DeviceError("显卡推理中断。")
            if not finish or not text.strip():
                raise Problem("本地模型没有返回完整内容。请检查模型的对话模板。")
            elapsed = time.monotonic() - start
            outputs = info.get("completion_tokens", timings.get("predicted_n", 0))
            return Prediction(
                text,
                info.get("prompt_tokens", timings.get("prompt_n", 0)),
                outputs,
                round(timings.get("predicted_per_second") or outputs / max(elapsed, 0.01), 2),
                round(elapsed, 2),
                finish == "length",
            )
        except httpx.HTTPError as e:
            raise _DeviceError("本机推理进程断开或超时，请重载模型。") from e
        finally:
            self.last_use = time.monotonic()
