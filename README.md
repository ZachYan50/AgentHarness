<p align="center">
  <img src="docs/A-Star/AgentHarness.svg" width="78" height="78" alt="AgentHarness 图标">
</p>

<h1 align="center">AgentHarness</h1>

<p align="center">在 Windows 上用本地小模型查文件、读文档、整理表格和操作桌面。</p>

<p align="center">
  <a href="https://github.com/ZachYan50/AgentHarness/releases/latest/download/AgentHarness-Windows-x64.zip"><strong>下载 Windows x64 免安装版</strong></a>
  · <a href="https://github.com/ZachYan50/AgentHarness/releases/latest">发布说明与校验值</a>
  · <a href="docs/快速开始.md">中文使用指南</a>
  · <a href="LICENSE">MIT</a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/preview-dark.png">
  <img src="docs/preview-light.png" width="100%" alt="AgentHarness 首页，含模型选择、权限切换、快捷任务和中文模型商店入口">
</picture>

AgentHarness 内置 [llama.cpp](https://github.com/ggml-org/llama.cpp) 推理引擎。下载一份兼容的 GGUF 模型就能开始。本地对话和文件处理无需云端模型、API Key 或 Ollama。

模型负责理解任务，应用负责选择技能、核对参数、询问操作权限和回读结果。例如，指定文件和表头后，金额合计由程序逐行计算，模型不必重新抄写每个数字。

## 第一次使用

1. 从 [Releases](https://github.com/ZachYan50/AgentHarness/releases/latest) 下载 `AgentHarness-Windows-x64.zip`。完整解压到可写文件夹，保留 `_internal` 和 `models`，双击 `AgentHarness.exe`。界面需要系统安装 [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)。
2. 打开「模型商店」，勾选「只看 GGUF」，选择指令对话模型，点「下载并导入」。已有单文件 GGUF v2/v3 时，直接用「本地模型 → 导入模型」。压缩包不含模型权重。
3. 内存有限可以先试 [Qwen2.5 1.5B Instruct](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF) 的 Q4_K_M 量化版。默认优先使用支持 Vulkan 的显卡，显卡不可用时会尝试 CPU。实际设备和分配层数可在模型页查看。
4. 先选「只读」，再从输入框左下角的「＋」选择一份测试文件。需要保存结果时，检查右上角的工作区，再切到「工作区内修改」。

> GitHub 的 **Source code** 压缩包用于开发。直接使用请下载名称含 **Windows-x64** 的 ZIP。当前提供的是未签名构建，可用同一版本下的 `.sha256` 文件核对下载内容。

## 试一个能核对结果的任务

点击首页「试用示例」，打开销售示例工作区。也可以把下面三行数据连同表头保存为 UTF-8 的 `销售记录.csv`，放进工作区。

~~~csv
品名,类别,金额
笔记本,文具,49.50
台灯,电器,120.00
铅笔,文具,8.50
~~~

| 输入 | 可以核对的结果 |
| --- | --- |
| 计算「销售记录.csv」的金额合计，列出算式 | 49.50 + 120.00 + 8.50 = 178.00 |
| 只统计「销售记录.csv」中类别=文具 的金额合计 | 命中两行，合计 58.00 |
| 把「销售记录.csv」按类别分组，统计金额合计，保存为「分类汇总.xlsx」 | 确认预览后写入两组结果，文具 58、电器 120 |

还支持按文件名或正文检索、PDF 文本提取、Word 与 PowerPoint 正文读取、生成报告、检查代码和翻译。输入 `/` 可以指定技能。按 `Ctrl + K` 搜索会话。自定义技能以 `SKILL.md` 存放，格式见 [内置技能](skills)。

## 权限与隐私

| 模式 | 本机文件与工具 |
| --- | --- |
| 聊天 | 根据输入的文字对话，不调用文件、网页和桌面工具 |
| 只读 | 可以读取当前账户可访问的本地文件，包括工作区外的文件。可以使用已开启的检索工具，观察窗口需要确认 |
| 工作区内修改 | 增加工作区内写入、编辑和移动。默认写前显示预览，支持的文件操作可从记录中撤销 |

- **系统操作**需要额外授权。桌面操作、PowerShell、启动程序和 MCP 会使用当前账户权限，可能影响工作区外的内容。请使用普通账户，逐项检查目标和参数。终端与网页操作无法通过文件撤销恢复。
- **联网是可选功能。** 模型商店连接 Hugging Face。智能搜索使用 Brave Search，深度调研使用 DeepSeek Search。两者使用各自的密钥，可能产生费用。密钥由当前 Windows 账户通过 DPAPI 加密保存。读取公开链接和交互式网页也会联网，网页交互需要 Edge 或 Chrome。
- **本地记录**保存在 `%LOCALAPPDATA%\AgentHarness`。会话、工具参数和文件片段可能以明文写入数据库。请勿把密钥、聊天数据库或私人文件放入公开问题和提交。

## 从源码构建

开发环境使用 Windows x64、Python 3.13 x64（含 `py.exe` 启动器）、Node.js 22.12+ 与 npm。本次构建使用 Node.js 24。首次构建需要访问 GitHub、PyPI 和 npm。

~~~powershell
git clone https://github.com/ZachYan50/AgentHarness.git
Set-Location AgentHarness
.\scripts\build.ps1
~~~

脚本创建 `.venv`，安装锁定依赖，下载并校验指定版本的推理引擎，构建 React 界面，然后用 PyInstaller 生成桌面程序。输出位于 `release\AgentHarness` 和 `release\AgentHarness-Windows-x64.zip`。

### 本地验证

~~~powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\ruff.exe check app.py harness scripts tests
npm.cmd --prefix ui run check
.\.venv\Scripts\python.exe scripts\check_ui.py
.\.venv\Scripts\python.exe scripts\check_ui.py --empty
.\.venv\Scripts\python.exe scripts\check_portable.py
.\.venv\Scripts\python.exe scripts\verify_release.py --offline
~~~

默认界面测试创建临时示例模型和工作区。桌面测试需要已登录的图形桌面，会打开专用测试窗口。**离线报告校验**只检查随仓库提供的历史结果，需要重新运行真实模型时请参阅[测试方法和数据](docs/验证说明.md)。

| 模块 | 职责 |
| --- | --- |
| [harness](harness) | 本地推理、权限、任务规划、模型下载、历史存储和工具 |
| [ui/src](ui/src) | 中文工作台、模型商店、会话和审批界面 |
| [skills](skills) | 九项内置技能的使用指南和触发条件 |
| [scripts](scripts) · [tests](tests) | 构建、回归、实机评估和分发检查 |

## 许可与致谢

项目原创代码采用 [MIT 许可证](LICENSE)。工具组织与按需加载技能的设计参考了 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)。感谢 [llama.cpp](https://github.com/ggml-org/llama.cpp)、[pywebview](https://github.com/r0x0r/pywebview) 和其他开源项目。

第三方组件保留各自的许可，见免安装包中的 `THIRD_PARTY_NOTICES.txt` 和 `_internal/runtime/LICENSE*`。模型权重以各发布者的许可为准。

[使用指南](docs/快速开始.md) · [显卡加速与排查](docs/GPU加速.md) · [测试记录](docs/验证说明.md) · [反馈问题](https://github.com/ZachYan50/AgentHarness/issues)
