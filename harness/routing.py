"""Ground high-confidence tasks before letting a small model choose an action."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .checklist import path_key, paths_in
from .permissions import Permissions

DESKTOP = r"窗口|控件|鼠标|键盘|屏幕|桌面操作|记事本|计算器|画图|资源管理器|打开应用|启动应用|点击.{0,6}按钮|快捷键|window\b"
DATA = r"表格|工作簿|数据表|\.csv|\.xlsx|\.tsv|excel|总计|均值|平均值|求和|销量|销售额"
ORGANIZE = r"文件整理|文件.{0,8}(分类|整理)|整理.{0,8}(文件|目录|工作区|桌面|下载)|分类整理|分类归档|移动|重命名|归档|改名|rename|move file"
CODE = r"代码|项目|源码|脚本|报错|单元测试|调试|修复|\.(?:py|ts|js|cpp|rs|css|html|vue|tsx|java)\b|bug\b|powershell|编程|函数|编译|算法|写程序"
TRANSLATE = r"翻译|英译中|中译英|翻成|译为|译成|译一下|将.{0,30}转为[英法德日中]文|translate|translation"
WRITING = r"润色|改写|优化措辞|文案|措辞|邀请函|写.{0,10}(?:邮件|说明信|短文|文章|作文|小说|短篇|通知|故事|发言稿|广告语|标语|演讲稿|介绍信)|rewrite|polish|copywriting"
REPORT = r"报告|纪要|摘要|总结材料|撰写|周报|月报|汇报|简报|总结成|总结一下|起草|调研.{0,10}并.{0,5}写"
FILES = r"工作区|电脑[里上]|桌面|下载(?:目录|文件夹|[里中内])|磁盘|驱动器|[A-Za-z]\s*盘|本机|本地文件|文件|文件夹|目录|文档|盘符|硬盘|[a-z]:[\\/]|(?:[.\s]|^)(?:txt|pdf|docx|pptx|md|json|xml|yaml|log)\b"
RESEARCH = r"https?://|网页|上网|网站|网址|浏览器|联网|网上|上网|百度一下|搜一搜|搜一下|搜索引擎|调研|深度研究|深入研究|交叉验证|多源检索|deep research|website|web search|search (?:the )?(?:web|internet)"
FRESH = r"最新|实时|时事|今日|今天.{0,12}(?:天气|气温|价格|新闻|股价|汇率|油价)|最近.{0,15}(?:新闻|发布|新出|消息|更新|动态|模型)|(?:目前|现在|当前).{0,30}(?:价格|版本|发布|更新|模型|新闻|汇率|天气|比分)|(?:天气|新闻|股价|价格|汇率|比分).{0,10}(?:现在|今天|如何|多少|怎样)|\b(?:current|latest|news|weather)\b"
NO_WEB = (
    r"(?:不(?:需要|允许|可以|要|想|用|许|可|必|准|得)?|禁止|别|无需|勿)"
    r"(?:再|去|在|自行|主动|自动|使用|进行|用|做|通过|调用|打开|任何|外部|访问网络|访问互联网|访问公开)?"
    r"\s*(?:(?:(?:[A-Za-z-]{1,20}|[\u4e00-\u9fff]{2})\s*)?(?:搜索|检索)|上网|网上|联网|网络|网页|互联网|访问外网|外网|搜索|访问(?!其[他它]|别的|额外)|查网)"
    r"|(?:仅|只)(?:在|使用)?本地|离线(?:回答|处理|作答|模式|查询)"
    r"|(?:只|仅)(?:依靠|依赖|靠|用|凭|使用|根据)(?:你|自身|自己|已有|既有|当前|本身|的|内部|学过|现有)*(?:知识|记忆|常识|训练数据)"
    r"|\boffline\b|\b(?:do\s+not|don['’]t|no|without)\s+(?:use\s+|using\s+|access(?:ing)?\s+)?(?:the\s+)?(?:internet|web|search|brows\w*|network)\b"
)
URL = r"""https?://[^\s<>\x60"'“”「」，《》。！？、；]+"""
RETRY = r"^\s*(?:(?>那你|那|你|请你|请|帮我|麻烦|现在|这次|刚才|还是|换了权限|已经改了|已经开了|能不能|再|重新|继续|不妨|也|还|仍|就|，|,|了|又|怎么|依然|到底|到底能|好像|不|再来|试试看|试试|试下|试一下|试一次|试一遍|试|做一次|行|可以|可以了|能|成功|好|呢|吗|呀|啊|吧|看|看看|搜一遍|查一次|重试|查一下|搜一下|执行一次|retry|try again|now|\s)+)[?？。！!~]*$"
CAPABILITY = r"(?:你(?:现在|到底|目前)?(?:能不能|可以|是否|能|可不可以|会|有没有|有权限|支持|到底能不能|能否|没法|不能)|(?:能不能|能否|可不可以|可以|支持|有没有权限|是否能|是否可以|能).{0,8}(?:吗|嘛|不|么)|(?:当前|现在|你).{0,10}(?:权限|能力)|为什么.{0,6}不能|can you|do you have)"
SCOPE_WORDS = r"权限|能力|读取|访问|查看|文件|电脑|本机|工作区|磁盘|硬盘|联网|上网|网页|搜索|工具|技能|桌面|窗口|internet|files|web"
CONTROL = r"点击|按下|输入|填写|填入|键入|双击|右击|滚动|操作.{0,6}(?:记事本|窗口|软件|应用)|快捷键"
NEG_CONTROL = r"(?:不(?:要|用|需要)?|勿|禁止|别).{0,5}(?:点击|输入|操作)|只(?:读|看|查看)|仅列出"
CMD = r"(?:用|执行|通过|运行).{0,10}(powershell|bash|命令|终端)|在终端|^(?:powershell|bash)\s"
IGNORE_CMD = (
    r"(?:不(?:要|用|需要)?|禁止|无需|别|勿)(?:使用|运行|执行|用)?(?:命令|脚本|powershell|bash|终端|测试)"
)
WRITE_TARGET = r"(?:另存[为到]?|保存[为到]|写到|写入到?|输出到|导出[为到至]?|存到|存为|创建(?:文件)?|新建(?:文件)?|移动到|重命名为|改名为|生成|\b(?:create|save as|save to|write to|move to|export to)\s+)"
SAVE = rf"(?:{WRITE_TARGET}|保存)"
ABS = re.compile(
    r"""(?<![A-Za-z])(?:[a-z]:[\\/]|%[A-Za-z]+%[\\/]|~[\\/]|(?:桌面|文档|下载|图片|视频|音乐|用户目录)[\\/])[^<>:*?"|，。？！；、“”「」《》\x60\r\n]*""",
    re.I,
)
EXT = r"\.[A-Za-z0-9]{1,10}(?![a-zA-Z0-9.\\/])"
EXPLAIN = r"^(?:请问|想知道|告诉我|请告诉我|请教一下)?(?:如何|怎么|怎样|能不能介绍|解释一下|解释下|what is|how (to|can|do))"


def has(expr, text):
    return bool(re.search(expr, text, re.I))


def retry(text):
    text = text.strip()
    return bool(
        text
        and 1 < len(text) < 50
        and has(RETRY, text)
        and has(
            r"现在|这次|试|行|可以了吗|可以了么|能了吗|依然|还是不|retry|now|again|重新|再来|换了权限|查一次|搜一下|再搜|再查|又不|怎么还",
            text,
        )
    )


def previous_request(requests):
    return next((prior for prior in requests if not retry(prior) and prior.strip()), "")


def is_capability(text):
    return (
        len(text) <= 95
        and has(CAPABILITY, text)
        and has(SCOPE_WORDS, text)
        and not has(
            r"https?://|[a-z]:[\\/]|[a-z]盘|[\w-]+\.[a-z0-9]{1,7}\b|帮我|请你|搜索.{2,}(?:模型|新闻|天气)|搜一下|哪些文件|有什么文件|列出|请.{0,4}(?:打开|读取|操作)|最新|最近.{0,12}(?:新闻|消息|发布)|(?:搜|查|检索).{0,6}[a-z0-9]{2,}|(?:搜|查|检索).{0,8}(?:天气|价格|新闻|地址|模型|版本)",
            text,
        )
    )


def path_mentions(text):
    """Exact local paths, including quoted paths with spaces. Never infer a destination from a filename alone."""
    values = []
    for m in ABS.finditer(re.sub(URL, "", text, flags=re.I)):
        s = m[0].strip().rstrip("')）] ")
        quoted = m.start() > 0 and m.string[m.start() - 1] in "\"'“「《\x60"
        if not quoted:
            s = re.split(
                r"\s+(?:目录下|文件夹里|中|下|里|里面|搜索|查找|的文件|有哪些|是否有|包含|是否存在|找一下|名叫)(?:的|是否|有|可|含|所|\s|$)",
                s,
                maxsplit=1,
            )[0].strip()
            exts = list(re.finditer(EXT, s))
            if exts:
                last = next(
                    (
                        x
                        for x in exts
                        if has(
                            r"^\s*(?:和|与|再|并|中|内|里|的|下|,|$|及|然后|请|文件|改为)|^\s+[^\s]",
                            s[x.end() :],
                        )
                    ),
                    exts[-1],
                )
                s = s[: last.end()]
            else:
                s = re.split(
                    r"\s+(?:里|下|中|目录|文件夹|并|的|有哪些|里面|搜索|查找|查一下|名叫|下的|所有|包含|列出|有多少)|(?:目录|文件夹)?(?:里|下|中)(?:都有|有|的|面|包含|搜索|找|所有)|有哪些|里面|中的|里的|下面|[,'）]",
                    s,
                    maxsplit=1,
                )[0].strip()
        if s and s not in values:
            values.append(s)
    return values


def verbs(text):
    for path in path_mentions(text):
        text = text.replace(path, " <path> ")
    # A modification timestamp is metadata, not an edit instruction.
    return re.sub(
        r"(?:(?:最后(?:一次)?|最近(?:一次)?|最新|上次|刚刚?)(?:被)?(?:修改|更改|更新)(?:过|的|时间|日期|于)|(?:修改|更改|更新)(?:时间|日期|记录))",
        " 文件日期 ",
        text,
    )


def destination(text):
    for path in path_mentions(text):
        if has(SAVE + r"""\s*(?:到|为)?[\s"'“「《\x60]*$""", text.split(path)[0]):
            return path
    return ""


def public_terms(text):
    # Only input supplied directly by the user. File contents, model output, memory and prior answers stay local.
    val = re.split(
        r"(?i)[，,。;；\n]?\s*(?:并且|然后|再|并|同时|顺便|把结果)?\s*(?:将结果|把结果|把它|将它)?\s*(?:保存(?:为|到)|另存|写入|导出|存到|输出到|存为|写到|生成.{0,6}文件|整理成|写一份|形成报告|写成|总结成|附(?:上)?(?:网址|来源|链接|引用)|给出(?:网址|来源|链接|引用)|列出来源|注明来源|用中文回答|不要编造|只回答|只告诉我)",
        text,
        maxsplit=1,
    )[0].strip()
    val = re.sub(
        r"^(?:(?:你好|您好|请你|请问|请|能不能|可不可以|可以|你|能否|能(?=联网|上网|帮我|搜索|查)|麻烦|帮我|帮忙|帮|麻烦你|给我|在|去|用|通过|一下|使用|去网上|上网|网上|联网|网络|网页|搜索引擎|互联网|百度|必应|查一下|搜一下|查一查|搜一搜|查查|搜搜|搜下|查下|找一下|搜寻|检索|搜集|查找|查询|搜索|搜|查|找|智能搜索|深度调研|深度搜索|深度检索|深度研究|深入调研|深入搜索|深入研究|多源检索|多源搜索|交叉验证|交叉核对|deep research|调研|看看|告诉我|web search|search (?:the )?web for|[:：，, ]))+",
        "",
        val,
        flags=re.I,
    )
    val = re.sub(
        r"(?:[，,。;；]\s*(?:请|要|并|帮我|需|只|返回|提供|用|附|带|整理|再|写|不要|别|给我).*)$", "", val
    ).strip()
    return re.sub(r"(吗|呀|吧|呢|嘛)$", "", val.strip(" \t\r\n:：\"'“”「」?？。!！")).strip()


def inventory_query(text, folder):
    """Translate explicit filename, type, count and ordering requests into small bounded scans."""
    scope = folder or ("*" if has(r"电脑|全盘|本机|所有磁盘|所有盘|硬盘|整台", text) else ".")
    body = text.replace(folder, "") if folder else text
    if has(
        r"正文|内容|关键词|关键字|字符串|第几行|文档[中里内]的?(?:最新|最大|最近)(?:的)?(?:数据|信息|记录|日期|金额)|查找并替换|分组|求和|合计|(?:表格|表中).{0,12}(?:行|列|金额)",
        body,
    ):
        return
    if has(
        r"文件名(?:字|称)?(?:里|中)?(?:含有|包含|含|有|为|是|叫)|(?:名字|名称)(?:含有|包含|含|有|为|是|叫)|名为|名字叫|名称为|叫做",
        body,
    ):
        return
    if has(r"[\w-]\.(?:[a-z0-9]{1,12})(?![a-z0-9])", body):
        return
    counting = has(
        r"几个|几份|多少(?:个|份|张|部|首|条|种)?|数一?数|数一下|统计.{0,10}数[目量]|文件数量|(?:文件夹|目录)数量|总数",
        body,
    )
    largest = has(r"(?:体积|占用|大小)?最大|按大小.{0,8}(?:降序|从大|排序)|最占空间", body)
    newest = has(
        r"最新|最近(?:被)?(?:的|修改|更新|更改|改动)|(?:修改|更新)时间.{0,8}(?:倒序|降序|最近|从新)", body
    )
    if not (
        counting
        or largest
        or newest
        or has(r"找|查|搜|所有|全部|哪些|列出|列一|有没有|是否有|是否存在|有哪些|有啥|有些什么|[*.]\.", body)
    ):
        return
    if has(
        r"最[大小].{0,5}(?:文件夹|目录)|任务|网页|新闻|官网|天气|模型版本|汇率|价格|最近.{0,5}(?:天|周|月|小时)|大于|小于|超过|不[足到]|每个|分别|按类别",
        body,
    ):
        return
    ext = re.search(
        r"(?<![a-z])(?:\*\.)?(pdf|docx|xlsx|xls|pptx|txt|csv|tsv|md|json|png|jpe?g|doc|zip|log|py|html|mkv|mp[34]|mov|wav|rar|7z|heic|webp|exe|gguf)(?![a-z0-9])",
        body,
        re.I,
    )
    family = next(
        (
            k
            for k, pat in (
                ("word", r"(?<![a-z])word(?![a-z])"),
                ("excel", r"excel|电子表格"),
                ("slides", r"ppt|演示文稿|幻灯片"),
                ("image", r"照片|图片|相片"),
                ("video", r"视频|影片"),
                ("audio", r"音频|音乐|歌曲"),
                ("archive", r"压缩(包|文件)"),
                ("text", r"文本文件|纯文本文档"),
            )
            if has(pat, body)
        ),
        "",
    )
    if not (ext or family or (largest or newest or counting) and has("文件|目录|文档|材料|资料", text)):
        return
    if has(r"[「“《\x60\"'][^」”》\x60\"']{1,80}[」”》\x60\"']", body):
        return
    args = {"query": ("*." + ext[1].lower()) if ext else "*", "path": scope}
    if not ext:
        directory = has(r"几个(?:子)?(?:目录|文件夹)|多少个?(?:子)?(?:目录|文件夹)|(?:子目录|文件夹)数量", body)
        args["kind"] = family or ("directory" if directory else "file")
    elif counting or newest or largest:
        args["kind"] = "file"
    if newest or largest:
        args["order"] = "largest" if largest else "newest"
        n = re.search(
            r"(?:前|最大的?|最近(?:被)?(?:修改|更改|更新)?(?:过)?的?|最新的?|头)\s*([0-9]{1,3}|[一二两三四五六七八九十])\s*(?:个|份|张|部|首|条|名)?",
            body,
        )
        if n:
            val = n[1].replace("两", "二")
            args["limit"] = min(100, max(1, int(val) if val.isdigit() else "零一二三四五六七八九十".index(val)))
        else:
            args["limit"] = 5 if has("哪些|几个|列出|多个|前几|排序", body) else 1
    if counting:
        args["count"] = True
    if has(r"不含子|不包括子|不递归|只看(?:当前|这[一层])|仅本层|仅当前|仅第一层|只查(?:当前|这[一层])", text):
        args["recursive"] = False
    return "find_files", args


def local_probe(text, paths):
    """Bind well-specified read actions, leave ambiguous paths to the planner."""
    folder = paths[0] if paths else ""
    if not folder:
        drive = re.search(r"([a-z])\s*盘", text, re.I)
        alias = re.search(
            "用户目录|桌面|下载(?:文件夹|目录)?|我的文档|(?:我的|系统)?文档(?:文件夹|目录)|图片文件夹|音乐文件夹|视频文件夹",
            text,
        )
        if drive:
            folder = drive[1].upper() + ":\\"
        elif alias:
            folder = (
                re.sub("^(?:我的|系统)|文件夹|目录$", "", alias[0]) if alias[0] != "用户目录" else "用户目录"
            )
    if len(paths) < 2 and not (paths and has(EXT + "$", folder)):
        inventory = inventory_query(text, folder)
        if inventory:
            return inventory
    if (
        not folder
        and has(
            r"盘符|哪些盘|几个盘|有哪些磁盘|所有磁盘|硬盘|常用目录|(?:这台|我的|我)?电脑(?:上|里)?.{0,5}(?:有哪些|有什么|所有文件|全部文件)|(?:有哪些|列出|查看).{0,5}(?:本机|本地|电脑|磁盘|驱动器)",
            text,
        )
        and not has("查找|搜索|找一下|找出|搜一下|文件名|名称包含|名字包含", text)
    ):
        return "list_locations", {}
    if (
        folder
        and not paths
        and not has(r"名称包含|名字包含|文件名|查找|找出|搜索|搜一下|找一下|创建|新建|写入", text)
    ):
        named_name = re.search(
            r"""[「“《\x60"']([^「“《\x60"'」”》\n<>:*?|\\/]{1,220}\.[a-z0-9]{1,9})[」”》\x60"']""", text, re.I
        )
        leaf = named_name[1] if named_name else ""
        if not leaf:
            names = paths_in(text)
            if len(names) == 1 and "/" not in names[0]:
                leaf = re.sub(
                    r"^.*?(?:桌面上?的?|下载(?:文件夹|目录)?[里中下]?的?|[a-z]盘(?:根目录)?[里中下]?的?)",
                    "",
                    names[0],
                    flags=re.I,
                )
        if leaf:
            folder = folder.rstrip("\\/") + ("\\") + leaf
    if has(
        r"文件名|文件名称|名字叫|名称包含|名字包含|找到|找找|帮我找|[全磁硬]盘搜|全盘查找|找一下|查找|找出|搜索|搜一下|在哪里|在哪个目录|放在哪|在哪儿|位置在哪|在哪个文件夹|文件在哪|在哪个盘|是否有|有没有.{0,50}(?:文件|\.[a-z0-9]+)",
        text,
    ):
        by_content = has(
            "正文|内容|文本中|关键词|关键字|哪一行|第几行|包含.{1,18}的行|文中|字符串|代码里|代码中", text
        ) and not has(r"文件名|名称包含|名字包含|名为|名叫|找到?[^，。]{0,30}\.[a-z0-9]{1,8}", text)
        if has("找到|查找|找出|名字叫|文件名|按名称", text) and has(
            "然后|接着|之后|并读|再读|读取里面|阅读其", text
        ):
            by_content = False
        capture = re.search(
            r"""[「“《\x60"']([^「“《\x60"'」”》\n]{1,250})[」”》\x60"']""",
            text.replace(folder, "") if folder else text,
        )
        name = capture[1] if capture else ""
        if not name:
            clean = text.replace(folder, " ") if folder else text
            pat = re.search(r"(?:[\w*-]+(?:[.][\w*-]+)*\.[A-Za-z0-9]{1,9})(?![a-z0-9])", clean, re.I)
            if pat:
                name = re.sub(
                    r"^.*?(?:搜索|查找|找出|找到|找一下|有没有|是否有|名叫|文件名是|文件名为|搜一下|帮我找一下|帮我找|帮我搜一下|帮我搜|文件名包含|叫做|名称含)",
                    "",
                    pat[0],
                )
            else:
                part = re.search(
                    r"(?:文件名(?:字|称)?(?:里|中)?(?:含有|包含|含|有|为|是|叫)|(?:名称|名字)(?:包含|为|是|含有)|名为|名叫|叫做|关键[词字][：:为是]?|包含|搜索|查找|搜一下|找一下|找出)\s*([^，。？！,?\n]+)",
                    clean,
                )
                specific = re.search(
                    r"(?:文件名(?:字|称)?(?:里|中)?(?:含有|包含|含|有|为|是|叫)|(?:名称|名字)(?:包含|为|是|含有)|名为|名叫|叫做)\s*([^，。？！,?\n]+)",
                    clean,
                )
                if specific and not by_content:
                    part = specific
                if part:
                    name = re.sub(
                        r"(?:的(?:全部|所有)?文件(?:夹)?|文件夹|的文档|的行|这个文件|在哪.*|文件在哪.*)(?:有多少个?|有几个)?$",
                        "",
                        part[1],
                    ).strip()
        if not folder and has(
            r"^(?:我(?:的)?|这个|这台|整台)?(?:电脑|本机)(?:上|里|里面)?(?:的)?(?:所有|全部)?(?:文件)?$",
            name.strip(),
        ):
            return "list_locations", {}
        if name and not has(r"^(?:电脑|文件|所有|本地|本机|和|整个|工作区|一下|全盘|目录|资料)$", name):
            all_disks = not by_content and has(
                r"全盘|整台|整个电脑|电脑|本机|所有磁盘|所有盘|硬盘|在哪|找不到", text
            )
            args = {"query": name, "path": folder or ("*" if all_disks else ".")}
            if not by_content and has(r"有多少|几个|数一?数|数一下|文件数量|总数", text):
                args.update(
                    kind="directory" if has("多少个?文件夹|文件夹数量|几个文件夹", text) else "file", count=True
                )
            return ("search_text" if by_content else "find_files"), args
    if folder:
        if has("多大|属性|大小|最后修改|修改时间|文件信息|存在吗|是否存在", text):
            return "file_info", {"path": folder}
        if has("字节|十六进制|二进制|hex", text):
            offset = re.search(r"(?:偏移量?|offset)\s*(\d+)", text, re.I)
            size = re.search(r"(\d+)\s*(?:个)?字节", text)
            return "read_bytes", {
                "path": folder,
                "offset": int(offset[1]) if offset else 0,
                "size": min(2048, int(size[1])) if size else 128,
            }
        if len(paths) < 2 and (has(EXT + "$", folder)):
            args = {"path": folder}
            page = re.search(r"第\s*(\d+)\s*(?:页|行)", text)
            if page:
                args.update(start=int(page[1]), lines=1)
            return "read_text", args
        if len(paths) < 2:
            return "list_files", {"path": folder}
    return None


def custom_score(item, text):
    t = text.lower()
    value = 0
    for part in [item["name"], item["id"], *item.get("triggers", [])]:
        if len(part) > 1 and part.lower() in t:
            value = max(value, 10 + len(part))
    if not item.get("builtin", True):
        tokens = set(
            re.findall(r"[a-z][a-z0-9_-]{2,}|[\u3400-\u9fff]{2,}", item.get("description", "").lower())
        )
        for part in tokens:
            if len(part) > 2 and part in t:
                value = max(value, 5 + len(part))
    return value


@dataclass
class Intent:
    search: bool = False
    browser: bool = False
    online: bool = False
    local: bool = False
    fresh: bool = False
    url: str = ""
    urls: list[str] = field(default_factory=list)
    query: str = ""
    paths: list[str] = field(default_factory=list)
    selected: list = field(default_factory=list)
    probe: tuple | None = None
    reply: str = ""
    suggest: str = ""
    notice: str = ""
    explained: bool = False
    prose: bool = False


def identify(text, skills, chosen, perm: Permissions, open_app=False, save=False):
    plan = Intent()
    q = text.strip()
    url = re.search(URL, q, re.I)
    plan.url = url[0].rstrip(",.;:!?)]") if url else ""
    plan.urls = list(dict.fromkeys(v.rstrip(",.;:!?)]") for v in re.findall(URL, q, re.I)))
    target = destination(q)
    plan.paths = [p for p in path_mentions(q) if p != target]
    plan.local = bool(
        plan.paths
        or has(FILES, q)
        or has(
            r"本地.{0,6}(?:搜索|查找|搜一下)|电脑|全盘|[*.][\w-]+\.(?:txt|md|xlsx|csv|pdf|docx)|源代码|代码[里中]|项目[里中]",
            q,
        )
    )
    plan.fresh = has(FRESH, q)
    system_cmd = has(CMD, q) and not has(IGNORE_CMD, q)
    plugin = has(r"\bmcp\b|MCP服务|MCP工具|MCP插件", q) and not has("不.*MCP", q)
    desktop = perm.scoped or open_app or chosen == "desktop" or has(DESKTOP, q)
    if (
        (plan.local and not perm.scoped and not open_app and not has("控件|按钮|窗口|鼠标|键盘|点击", q))
        or plan.url
        and not perm.scoped
        and not open_app
    ):
        desktop = False
    report = has(REPORT, re.sub(r"[^\\/，。\s]*?(?:报告|纪要|周报|摘要)\.[a-z]{1,8}", "", q))
    translate = has(TRANSLATE, q) or chosen == "translate"
    writing = has(WRITING, q) or chosen == "writing"
    data = has(DATA, q)
    code = has(CODE, q)
    organize = has(ORGANIZE, q)
    if (
        not perm.scoped
        and not chosen
        and len(q) < 60
        and has(
            r"^(?:你好[，,]?)?(?>请问|请|告诉我|说说|介绍一下|展示|列出|查看|你|现在|目前|当前|能用|能|会|都|可以|支持|自动|选择|调用|使用|的|有|哪些|什么|几个|多少|可用|这个模式|在|下|\s)*技能(?:列表|库|有哪(?:些|几个)|有哪些|有什么|吗|可以用|能用|可用|怎么用|如何使用|怎么选|\s)*[？?。！!]*$",
            q,
        )
    ):
        names = []
        for ident, item in skills.items():
            if perm.mode == "chat" and ident in ("desktop", "files", "research", "organize"):
                continue
            if ident == "research" and not perm.allows("web_search"):
                continue
            if ident == "desktop" and not perm.allows("list_windows"):
                continue
            names.append(item["name"])
        plan.reply = perm.description() + "\n\n"
        plan.reply += (
            "当前可自动选择的技能有" + "、".join(names) + "。直接描述任务即可，也可输入 / 指定技能。"
            if names
            else "当前没有已启用的技能。可以到「技能库」中启用。"
        )
        return plan
    if not perm.scoped and not chosen and is_capability(q):
        plan.reply = perm.description()
        if perm.mode != "chat":
            plan.reply += "\n\n我不会预先扫描你的电脑。可以直接给我完整路径，或用「＋」选择文件或文件夹。"
        return plan
    explicit = has(r"联网|网页搜索|网上|上网|百度一下|网络搜索|搜索引擎|互联网搜|web search|search the web", q)
    # Ignore the output filename when identifying the information source.
    subject = re.split(
        r"[,，。；]?\s*(?:并|然后|再)?(?:保存为|保存到|另存为|存到|写入|导出[为到至]|写成|写到|输出到)",
        q,
        maxsplit=1,
    )[0]
    local_input = bool(
        path_mentions(subject)
        or has(
            r"桌面|下载目录|下载文件夹|下载[里中内]|全盘|工作区|硬盘|磁盘|驱动器|文档[里中内]|本地.{0,12}(?:文档|文件|程序|软件|视频|照片|项目|目录|表格)|最近(?:修改|更改|更新).{0,15}(?:文件|资料|文档)|(?:文件|文档)的?(?:修改|更改|更新)时间|电脑(?:配置|型号|内存|系统|安装)|我的(?:电脑|文件|桌面|手机|资料|邮件|账户|账号)|[a-z]\s*盘|本机|本地(?:查|搜|找|资料|文件|目录|磁盘|电脑|项目)|文件名|我的电脑|电脑上|电脑里|这台电脑|目录|文件夹|文件里|文件中|代码中|项目中|项目里|源代码中|引用路径|[\w*]\.(?:txt|md|xlsx|csv|tsv|docx|pptx|pdf|py|js|log|json|xml)(?![a-z])",
            subject,
        )
    )
    if (
        not explicit
        and not plan.url
        and has(r"文件|我的文档|下载目录|电脑上|电脑里|本地模型|本地软件|项目[中里内]|文档[里中内]", subject)
    ):
        local_input = True
    online = bool(
        plan.url
        or explicit
        or chosen == "research"
        or not local_input
        and (
            has(RESEARCH, subject)
            or plan.fresh
            or has(
                r"搜索|查一下|查一查|帮我查|查查|(?:查询|查下|查询一下).{0,48}(?:时间|地址|开放|景点|价格|日期|发布|资料|政策|时刻|百科|说明|规则|标准|教程|新闻|赛程|门票)|帮我搜|搜搜|搜下|帮忙搜|网上查|查下|查找.{0,10}资料|官网|(?:天气|气温|汇率|股价|油价|热搜|比分)",
                subject,
            )
        )
    )
    if (
        not plan.url
        and (translate or writing or code and has(r"编写|写一|实现|如何|怎样|怎么做", q))
        and not has(
            r"^(?:请|帮我|麻烦)?(?:联网|上网|网上|搜索|查找|查询|搜一下|智能搜索|深度调研|深入调研|深度研究|调研)",
            q,
        )
    ):
        online = False
    if not plan.url and (
        plan.local
        and has(
            r"[A-Za-z]\s*盘|查找.{0,18}文件|目录下|我电脑|电脑里|电脑上|本机|盘符|硬盘|工作区|文件正文|文档里|桌面",
            subject,
        )
        or has(r"文件名|文件里|文件夹|文件中|引用路径", subject)
    ):
        online = False
    no_web = has(NO_WEB, q)
    if perm.scoped or no_web:
        online = False
    plan.explained = (
        not chosen
        and not perm.scoped
        and has(EXPLAIN, q)
        and not explicit
        and not plan.url
        and not plan.paths
        and not plan.fresh
    )
    if no_web and not (plan.local or save or desktop or system_cmd or plugin):
        plan.explained = True
    if plan.explained:
        online = False
    plan.online = online
    plan.browser = bool(
        online
        and plan.url
        and len(plan.urls) == 1
        and perm.writable
        and has("打开网页|打开网站|浏览器|点击|填写|滚动|控件|打开网址|访问并操作", q)
    )
    plan.search = online and not plan.url
    if plan.search:
        plan.query = public_terms(q)
    if plan.local and not online and not desktop:
        plan.probe = local_probe(q, plan.paths) if not (target and not plan.paths) else None

    def select(ident):
        s = skills.get(ident)
        if not s or s in plan.selected or len(plan.selected) >= 3:
            return
        if perm.scoped and ident != "desktop":
            return
        if perm.mode == "chat" and ident in ("desktop", "files", "research", "organize"):
            return
        if ident == "research" and ("web" not in perm.groups or not online):
            return
        if ident == "desktop" and "desktop" not in perm.groups:
            return
        plan.selected.append(s)

    if chosen:
        select(chosen)
    if perm.scoped:
        select("desktop")
    custom = sorted(
        ((custom_score(s, q), k) for k, s in skills.items() if not s.get("builtin", True)), reverse=True
    )
    if custom and custom[0][0] >= 5:
        select(custom[0][1])
    if online:
        select("research")
    elif desktop:
        select("desktop")
    elif (
        plan.probe and plan.probe[0] in ("find_files", "list_locations", "file_info", "read_bytes") and not save
    ):
        select("files")
        if data and has("汇总|合计|求和|各列|均值|平均值", q) and not has("文件名", q):
            select("data")
    elif organize:
        select("organize")
    elif data:
        select("data")
    elif code:
        select("code")
    elif plan.local and not report:
        select("files")
    if translate:
        select("translate")
    elif writing:
        select("writing")
    if report:
        select("report")
    if not online and not desktop and not organize and plan.local and not code and not data:
        select("files")
    # A text-only request remains tool-free even under broader permissions.
    plan.prose = bool(
        not online
        and not perm.scoped
        and not desktop
        and not plugin
        and not system_cmd
        and not save
        and not plan.local
        and (
            translate
            or writing
            or code
            and not has(r"项目|源码|运行|执行|测试|检查|修复|目录|文件", q)
            or report
            and not has(r"阅读|根据.{0,10}材料|材料|工作区|文件", q)
            or any(not item.get("builtin", True) for item in plan.selected)
        )
    )
    if plan.explained:
        plan.selected = [
            s for s in plan.selected if s["id"] not in ("research", "files", "desktop", "organize")
        ]
        return plan

    control = desktop and (open_app or has(CONTROL, q) and not has(NEG_CONTROL, q))
    access_files = bool(
        plan.paths
        or (local_input or plan.local)
        and has(
            "列出|看看|读取|提取|查找|找出|查看|文件中|有哪些|有多少|几个|最大|最近修改|工作区|桌面|搜索|归档|重命名|目录下|打开|磁盘|电脑上",
            q,
        )
    )
    if perm.mode == "chat":
        if online or access_files or system_cmd or plugin or desktop or save:
            plan.suggest = "write" if save or system_cmd or plugin or control else "read"
            label = "工作区内修改" if plan.suggest == "write" else "只读"
            plan.reply = "当前是「聊天」，没有调用工具。请切换到「" + label + "」后重试这个任务。"
        return plan
    if not online and has("文件名包含「」|文件名包含“”", q):
        plan.reply = "请补充要查找的文件名或关键词。"
        return plan
    if online:
        if "web" not in perm.groups:
            plan.reply = "网页工具已关闭。请在「设置 → 工具权限」打开网页工具后重试。"
            plan.suggest = "settings"
        elif len(plan.urls) > 4:
            plan.reply = "本次可同时核对 4 个公开网址，请分批发送。"
        elif plan.search and local_input:
            plan.reply = (
                "请单独提供要联网搜索的公开关键词。本机文件路径、文件内容和聊天记录不会自动用作搜索词。"
            )
        elif plan.search and not plan.query:
            plan.reply = "想搜索什么内容？请给我具体的公开关键词或网页链接。"
        elif not plan.browser and plan.url and not perm.writable and has(r"点击|填写|提交|登录|输入框", q):
            plan.reply = "当前是「只读」，可以阅读公开网页，不能点击或填写表单。"
            plan.suggest = "write"
    if desktop and "desktop" not in perm.groups:
        plan.reply = "桌面工具已关闭。请在「设置 → 工具权限」中启用后重试。"
        plan.suggest = "settings"
    elif (system_cmd or plugin or control) and not perm.writable and not plan.explained:
        plan.reply = "当前是「只读」，不能运行命令、启动应用、调用外部程序或操作窗口。"
        plan.suggest = "write"
    elif (system_cmd or plugin or control) and not perm.system and not perm.scoped and not online:
        plan.reply = "这项任务涉及工作区以外的系统操作。请在「＋」里选择「本轮系统工具」，或直接指定一个目标窗口。每次操作仍需确认。"
        plan.suggest = "system"
    elif not perm.scoped and system_cmd and "shell" not in perm.groups:
        plan.reply = ("PowerShell") + " 已在设置中关闭。"
        plan.suggest = "settings"
    elif not perm.scoped and plugin and "mcp" not in perm.groups:
        plan.reply = "尚未配置可用的 MCP 服务，请在设置中添加可信的本地服务。"
        plan.suggest = "settings"
    if not perm.writable and save and not plan.reply:
        if (
            online
            or (data or report or code)
            and has("读取|总结|统计|汇总|总计|合计|报告|分析|检查|建议|计算", q)
        ):
            plan.notice = "当前为只读，本轮会展示结果，不会保存或修改文件。"
            plan.suggest = "write"
        else:
            plan.reply = "当前是「只读」，没有修改任何文件。切换到「工作区内修改」后，可在当前工作区保存文件。"
            plan.suggest = "write"
    return plan


def inferred_paths(q, target):
    exact = path_mentions(q)
    normalized = path_key(target)
    if exact:
        return [v for v in exact if path_key(v) != normalized]
    return paths_in(q, target)
