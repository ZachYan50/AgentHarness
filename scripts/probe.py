"""Local-only diagnostic: load GGUF, test chat, constrained tool selection and unloading."""

import asyncio
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from harness.inference import Engine
from harness.models import inspect_model, memory, MODEL_DIR


async def probe():
    file = (
        await asyncio.to_thread(Path(sys.argv[1]).resolve)
        if len(sys.argv) > 1
        else next(MODEL_DIR.glob("*.gguf"))
    )
    model = inspect_model(file)
    print(model, memory(), flush=True)
    e = Engine()
    try:
        await e.load(model, dict(ctx=4096, threads=4))
        print(e.status(), memory(), flush=True)
        msgs = [
            {"role": "system", "content": "你是中文助手。"},
            {"role": "user", "content": "一句话介绍你的能力。"},
        ]
        print("token count", await e.count(msgs), flush=True)
        print(await e.generate(msgs, limit=64), flush=True)
        msgs[-1]["content"] = (
            "帮我读取 test.txt。选择下一步，输出 JSON。工具：read_text 读取文件；finish 完成。"
        )
        output = {
            "oneOf": [
                {
                    "type": "object",
                    "properties": {"action": {"const": tool}, key: {"type": "string"}},
                    "required": ["action", key],
                    "additionalProperties": False,
                }
                for tool, key in [("read_text", "path"), ("finish", "answer")]
            ]
        }
        print(await e.generate(msgs, schema=output, limit=100), flush=True)
    finally:
        await e.close()
        print("closed", e.status(), flush=True)


if __name__ == "__main__":
    asyncio.run(probe())
