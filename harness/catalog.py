"""A single source of truth for model-facing schemas, validation and human-readable actions."""

from .platform_desktop import SHORTCUTS

SHELL_TOOL = "powershell"


def text(n=500, blank=False):
    return dict(type="string", minLength=0 if blank else 1, maxLength=n)


def num(low, high):
    return dict(type="integer", minimum=low, maximum=high)


def choice(*values):
    return dict(type="string", enum=list(values))


def array(schema, n):
    return dict(type="array", items=schema, minItems=1, maxItems=n)


def schema(props, required):
    return dict(type="object", properties=props, required=required.split(), additionalProperties=False)


def tool(title, desc, props=None, required="", group="read"):
    return (title, group, dict(description=desc, parameters=schema(props or {}, required)))


PATH = text(3000)
REF = text(32)
CELL = dict(type=["string", "number", "boolean", "null"], maxLength=2000)
CATALOG = {
    "list_locations": tool("查看磁盘和常用目录", "查看本地文件系统、当前工作区和常用文件夹的实际路径。"),
    "file_info": tool(
        "查看文件属性", "读取本机文件或文件夹的完整路径、大小和修改时间。", {"path": PATH}, "path"
    ),
    "read_bytes": tool(
        "读取文件字节",
        "按偏移读取本地文件的原始字节，返回十六进制。",
        {"path": PATH, "offset": num(0, 2**53 - 1), "size": num(1, 2048)},
        "path",
    ),
    "find_files": tool(
        "查找本机文件",
        "按文件名、类型和通配符查找本机文件，path 为 * 表示全盘。可统计数量或按大小、修改日期排序。",
        {
            "query": text(260),
            "path": PATH,
            "limit": num(1, 100),
            "kind": choice(
                "file", "directory", "word", "excel", "slides", "image", "video", "audio", "archive", "text"
            ),
            "order": choice("largest", "newest"),
            "count": {"type": "boolean"},
            "recursive": {"type": "boolean"},
        },
        "query",
    ),
    "web_search": tool(
        "网页检索",
        "按用户设置搜索，返回相关网页、出处和正文摘录。关键词仅来自用户指定的公开内容。",
        {"query": text(260)},
        "query",
        "lookup",
    ),
    "read_webpages": tool(
        "对照网页",
        "并行读取用户提供的 2 至 4 个公开网址，按来源编号。",
        {"urls": array(text(2000), 4)},
        "urls",
        "lookup",
    ),
    "read_webpage": tool(
        "读取网页正文", "读取用户指定的公开网页，提取正文和来源。", {"url": text(2000)}, "url", "lookup"
    ),
    "list_files": tool(
        "浏览文件",
        "列出本机目录。可用绝对路径，. 是工作区。默认深度 1，最多 250 项，截断后用 offset 继续。",
        {"path": PATH, "depth": num(1, 5), "offset": num(0, 2000000)},
    ),
    "read_text": tool(
        "读取文本",
        "读取本机文本、PDF、Word、PPT。start 从 1 开始，PDF 按页，文档按段，文本按行。",
        {"path": PATH, "start": num(1, 500000), "lines": num(1, 600)},
        "path",
    ),
    "search_text": tool(
        "搜索本机文本", "只搜索本地文件中的文字，不能联网。", {"query": text(300), "path": PATH}, "query"
    ),
    "read_sheet": tool(
        "读取表格",
        "读取 .xlsx / .csv / .tsv 表格，start 从 1 开始，最多 150 行、60 列。",
        {"path": PATH, "sheet": text(31, True), "start": num(1, 500000), "rows": num(1, 150)},
        "path",
    ),
    "summarize_sheet": tool(
        "统计表格",
        "由程序计算表格每个数值列的合计、均值、缺失数。首行是列名，最多 5000 行。",
        {"path": PATH, "sheet": text(31, True)},
        "path",
    ),
    "group_sheet": tool(
        "分组统计",
        "按列名 by 分组，统计列 value。sum合计，mean均值，min最小，max最大，count非空计数。",
        {
            "path": PATH,
            "sheet": text(31, True),
            "by": text(240),
            "value": text(240),
            "operation": choice("sum", "mean", "min", "max", "count"),
        },
        "path by value operation",
    ),
    "export_groups": tool(
        "导出分组表",
        "将刚才程序计算的完整分组结果保存为新的 .xlsx，无需转抄数字。",
        {"path": PATH},
        "path",
        "write",
    ),
    "write_text": tool(
        "写入文件",
        "写入完整 UTF-8 文本，自动创建父目录。已有文件优先使用 edit_text。",
        {"path": PATH, "content": text(90000, True)},
        "path content",
        "write",
    ),
    "edit_text": tool(
        "修改文本",
        "精确替换一段唯一原文。",
        {"path": PATH, "old": text(20000), "new": text(40000, True)},
        "path old new",
        "write",
    ),
    "write_sheet": tool(
        "写入表格",
        "生成单页 .xlsx，rows 为包含表头的二维数组，公式按文本保存。",
        {"path": PATH, "sheet": text(31, True), "rows": array(array(CELL, 60), 500)},
        "path rows",
        "write",
    ),
    "move_file": tool(
        "移动文件",
        "重命名或移动工作区中的单个文件，不覆盖；自动创建父目录。",
        {"path": PATH, "destination": PATH},
        "path destination",
        "write",
    ),
    SHELL_TOOL: tool(
        "运行 PowerShell",
        "使用 Windows PowerShell 5.1 在工作目录执行可审阅的命令。每次独立运行，最多 60 秒。",
        {"command": text(8000)},
        "command",
        "shell",
    ),
    "browser_open": tool(
        "打开网页", "用临时浏览器打开公开 HTTP(S) 地址，返回文字和控件编号。", {"url": text(2000)}, "url", "web"
    ),
    "browser_read": tool("查看网页", "刷新当前页面文字和控件编号。", group="web"),
    "browser_action": tool(
        "操作网页",
        "操作上次返回的控件 id。fill 填文本，enter 回车，select 选标签，滚动和后退无需 id。",
        {
            "action": choice("click", "fill", "enter", "select", "scroll_up", "scroll_down", "back"),
            "id": num(1, 120),
            "text": text(2000, True),
        },
        "action",
        "web",
    ),
    "open_app": tool(
        "启动应用", "仅按登记名称启动应用，禁止附加命令和参数。", {"name": text(96)}, "name", "desktop"
    ),
    "list_windows": tool("列出窗口", "列出可见应用的标题和当前窗口编号。", group="desktop"),
    "inspect_window": tool(
        "查看控件", "读取指定窗口的可访问控件、尺寸和相对坐标。", {"window": REF}, "window", "desktop"
    ),
    "control_action": tool(
        "操作控件",
        "用 inspect_window 返回的控件 id 操作。invoke 激活按钮，fill 替换输入框内容。无需鼠标坐标。",
        {"window": REF, "id": num(1, 140), "action": choice("invoke", "fill"), "text": text(1500)},
        "window id action",
        "desktop",
    ),
    "window_image": tool("截取窗口", "获取指定窗口截图。", {"window": REF}, "window", "vision"),
    "desktop_action": tool(
        "操作电脑",
        "向指定窗口发送一次操作。x,y 为窗口左上角起的原始像素。scroll 的 steps 正数向上。",
        {
            "window": REF,
            "action": choice("focus", "click", "double_click", "right_click", "scroll", "type", "key"),
            "x": num(0, 20000),
            "y": num(0, 20000),
            "text": text(1500),
            "key": choice(*SHORTCUTS),
            "steps": num(-10, 10),
        },
        "window action",
        "desktop",
    ),
    "mcp_list": tool(
        "查询 MCP 工具", "启动已配置的 MCP 服务，列出可用工具。", {"server": text(32)}, "server", "mcp"
    ),
    "mcp_call": tool(
        "调用 MCP 工具",
        "调用 MCP 工具。method 是已列出的工具名称，arguments 按输入定义填写。",
        {"server": text(32), "method": text(160), "arguments": {"type": "object"}},
        "server method arguments",
        "mcp",
    ),
}
WARN = {
    "lookup": "只使用本次提供的公开搜索词或网址。",
    "write": "即将改变工作区文件。确认路径和内容后再允许，可在会话中撤销。",
    "shell": "命令使用当前账户权限，可访问工作区外的文件、进程和网络。请检查全部命令。",
    "web": "使用独立浏览器访问网络。页面内容将传给当前模型。请检查网址、输入和提交操作。",
    "desktop": "真实窗口的标题或控件信息将传给当前模型。鼠标键盘会直接操作电脑，请检查目标窗口。",
    "vision": "窗口截图可能包含隐私信息。允许后图片将发送给当前模型。",
    "mcp": "启动第三方程序，具有当前账户的系统权限。只允许可信的程序和参数。",
}
