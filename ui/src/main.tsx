import { useCallback, useEffect, useRef, useState } from "react"
import { version } from "../package.json"
import { createRoot } from "react-dom/client"
import {
  Activity,
  ArrowDown,
  ArrowUp,
  ArrowUpRight,
  Blocks,
  Box,
  ChevronDown,
  ChevronRight,
  Cpu,
  Ellipsis,
  FileText,
  Folder,
  FolderOpen,
  FolderSymlink,
  History,
  AppWindow,
  PanelLeft,
  PanelRight,
  Paperclip,
  Pencil,
  Pin,
  Plus,
  Search,
  Settings2,
  ShieldCheck,
  Globe2,
  Square,
  SquarePen,
  Store,
  Trash2,
  X,
} from "lucide-react"
import { Logo, Landscape } from "./Art"
import { Active, ActionRow, ConfirmAction, Modal, modeIcons, Pop, SkillIcon } from "./components"
import { Models, Skills, Settings } from "./Pages"
import { Market } from "./Market"
import { SessionFinder, Transcript, useLogActions, useTimeline } from "./Timeline"
import {
  gb,
  engineDetail,
  short,
  type Mode,
  type Page,
  type State,
  type Skill,
  type Session,
  type Pulse,
  type FileItem,
  type RecordItem,
  modes,
  skillBlock,
  rpc,
  when,
  messages,
} from "./types"
import "./style.css"

const pageNames = {
  task: "新任务",
  models: "本地模型",
  shop: "模型商店",
  skills: "技能库",
  settings: "设置",
}
type WindowRef = { id: string; title: string; pid: number }
type Dialog = { title: string; body: string; label: string; ok: () => void }
const links = [
  ["search", "搜索会话", Search],
  ["models", "本地模型", Box],
  ["shop", "模型商店", Store],
  ["skills", "技能库", Blocks],
] as const
const quickTasks = {
  chat: [
    ["translate", "翻译文字", "保留专有名词和格式"],
    ["writing", "润色文案", "调整措辞与语气"],
    ["report", "整理纪要", "从对话里提炼重点"],
    ["code", "解释代码", "读懂粘贴的代码"],
  ],
  read: [
    ["files", "查找文件", "按名称查找本机文件"],
    ["research", "网页检索", "查原文，核对来源"],
    ["data", "分析表格", "计算合计与均值"],
    ["code", "检查代码", "梳理项目与运行方式"],
  ],
  write: [
    ["organize", "整理文件", "先给出分类方案"],
    ["research", "网页检索", "查原文，核对来源"],
    ["data", "分析表格", "核对数据，生成汇总"],
    ["code", "检查代码", "梳理项目与运行方式"],
  ],
}
function Desk({ initial }: { initial: State }) {
  const [s, set] = useState(initial),
    [sid, setId] = useState(initial.live?.sid || ""),
    [page, setPage] = useState<Page>("task")
  const [fold, setFold] = useState(false),
    [details, showDetails] = useState(false)
  const [busy, setBusy] = useState("")
  const [text, write] = useState(""),
    [mode, setMode] = useState<Mode>(initial.settings.mode),
    [skill, pick] = useState("")
  const [find, search] = useState(false)
  const [rename, edit] = useState<Session>(),
    [confirm, ask] = useState<Dialog>(),
    [toast, say] = useState("")
  const [targets, showWindows] = useState<WindowRef[]>()
  const [target, setTarget] = useState<WindowRef>()
  const [system, setSystem] = useState(false)
  const [firstTab, setFirstTab] = useState(0)
  const [files, showFiles] = useState<FileItem[]>(),
    [filter, setFilter] = useState(""),
    [refs, setRefs] = useState<string[]>([])
  const input = useRef<HTMLTextAreaElement>(null),
    body = useRef<HTMLDivElement>(null)
  const drafts = useRef(new Map<string, string>())
  const [jump, setJump] = useState(false)
  const tail = useRef(true),
    timer = useRef(0),
    currentId = useRef(sid)
  const timeline = useTimeline(sid, body, tail)
  const { events, stats, ready, latest, append } = timeline
  const { undone } = stats
  const live = s.live,
    current = s.models.find((m) => m.id === s.selected),
    recent = s.sessions.find((x) => x.id === sid),
    selected = recent || timeline.session,
    visibleSessions = !recent && selected ? [selected, ...s.sessions] : s.sessions
  const workspace = selected?.workspace || s.workspace,
    active = !!live,
    running = active && sid === live?.sid
  const used = s.skills.filter((x) => !s.settings.disabled.includes(x.id))
  const offered = used.filter((x) => !skillBlock(x.id, mode, s.settings.groups))
  const slash = /^\/[\w\u3400-\u9fff-]*$/.test(text)
    ? offered.filter((x) => x.id.includes(text.slice(1)) || x.name.includes(text.slice(1)))
    : []
  const samples = quickTasks[mode].filter(([id]) => offered.some((x) => x.id === id))
  const req = running && live?.pending
  const ModeIcon = modeIcons[mode]
  const notify = useCallback((msg: string) => {
    say(msg)
    clearTimeout(timer.current)
    timer.current = window.setTimeout(() => say(""), 4000)
  }, [])
  const confirmation = (title: string, body: string, ok: () => void, label = "确认") =>
    ask({ title, body, ok, label })
  const refresh = useCallback(async () => {
    const next = await rpc<State>("state")
    set(next)
    return next
  }, [])
  const change = async (
    method: string,
    data: any = {},
    success?: string,
    failure?: (error: string) => void,
  ) => {
    const block = !["open", "stop", "approve"].includes(method)
    try {
      if (block) setBusy(method)
      const res = await rpc<any>(method, data)
      if (method === "edit") timeline.updateSession(res)
      if (res?.models) set(res)
      else if (method !== "open") await refresh()
      if (success) notify(success)
      return res
    } catch (e) {
      if (failure) failure(messages(e))
      else notify(messages(e))
    } finally {
      if (block) setBusy("")
    }
  }
  const common = { state: s, change, notify, confirm: confirmation, busy }
  const loadSession = (next: string, discard = false) => {
    // Drafts are in-memory text only. Never carry attachments or per-turn
    // system/window approvals into another conversation.
    const old = currentId.current
    if (old) {
      drafts.current.delete(old)
      if (!discard && text && busy !== "send") {
        drafts.current.set(old, text)
        if (drafts.current.size > 24) drafts.current.delete(drafts.current.keys().next().value!)
      }
    }
    currentId.current = next
    setId(next)
    setPage("task")
    tail.current = true
    setJump(false)
    write(next ? (drafts.current.get(next) ?? "") : "")
    pick("")
    setRefs([])
    setTarget(undefined)
    setSystem(false)
    showWindows(undefined)
    search(false)
    if (!next) {
      showDetails(false)
      setTimeout(() => input.current?.focus(), 0)
    }
  }
  const startSkill = (item: Skill) => {
    if (active) {
      notify("当前任务结束后可以使用新技能。")
      return
    }
    if (!offered.some((x) => x.id === item.id)) {
      notify(mode === "chat" ? "这个技能需要只读或工作区内修改权限。" : "请先在工具权限设置中启用对应工具。")
      return
    }
    if (page !== "task") void loadSession("")
    setPage("task")
    setTarget(undefined)
    pick(item.id)
    const presets: Partial<Record<Mode, Record<string, string>>> = {
      chat: {
        data: "请根据下面贴出的表格进行分析，指出重要数字和可能的异常。\n",
        code: "请解释以下代码的用途和执行过程。\n",
        report: "请将下面的内容整理成会议纪要，列出决定和待办事项。\n",
      },
      read: {
        organize: "查看工作区，按文件类型给出整理建议，只列出方案。",
        report: "请阅读工作区的相关材料，在回复中给出简短报告，保留关键数据和出处。",
        data: "请分析工作区里的表格，计算合计，检查异常值，直接在回复中展示。",
        files: "帮我在电脑上查找文件名包含「」的文件。",
        desktop: "查看指定的应用窗口，只读控件内容。",
      },
    }
    write(item.id === "research" ? "联网搜索 " : presets[mode]?.[item.id] || item.prompt || "")
    if (item.id === "files" && mode === "read")
      setTimeout(() => {
        const p = input.current?.value.indexOf("」") ?? -1
        if (p > 0) input.current?.setSelectionRange(p, p)
      }, 15)
    setTimeout(() => input.current?.focus(), 0)
  }
  const chooseSkill = (item: Skill) => {
    setTarget(undefined)
    pick(item.id)
    if (text.startsWith("/")) write(text.includes(" ") ? text.slice(text.indexOf(" ") + 1) : "")
    input.current?.focus()
  }
  const stop = () => {
    void change("stop")
  }
  const send = async () => {
    if (target && text.trim().startsWith("/")) {
      notify("指定窗口已限定为桌面操作。请直接描述任务，或移除窗口后使用其他技能。")
      return
    }
    if (active || busy || !ready || !text.trim()) return
    if (!current) {
      setPage("models")
      notify("请先导入 GGUF 对话模型。")
      return
    }
    const line = text.trim()
    const parts = line.match(/^\/([\w-]+)(?:\s+(.*))?$/s)
    const from = parts ? used.find((x) => x.id === parts[1]) : null
    if (from && !offered.some((x) => x.id === from.id)) {
      notify(skillBlock(from.id, mode, s.settings.groups))
      return
    }
    if (from && !parts?.[2]) {
      chooseSkill(from)
      return
    }
    const prompt =
      (from ? parts![2] : line) +
      (refs.length ? "\n引用路径：" + refs.map((x) => "「" + x + "」").join("、") : "")
    setBusy("send")
    try {
      const next = await rpc<string>("send", {
        sid,
        text: prompt,
        mode,
        skill: target ? "" : from?.id || skill,
        target: target?.id || "",
        system: mode === "write" && system && !target,
      })
      drafts.current.delete(sid)
      if (currentId.current !== sid) {
        await refresh()
        return
      }
      setTarget(undefined)
      setSystem(false)
      write("")
      pick("")
      setRefs([])
      currentId.current = next
      setId(next)
      tail.current = true
      await refresh()
    } catch (e) {
      notify(messages(e))
    } finally {
      setBusy("")
    }
  }
  useEffect(() => {
    const update = () => {
      const t = s.settings.theme
      document.documentElement.dataset.theme =
        t === "system" ? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light") : t
    }
    update()
    const dark = matchMedia("(prefers-color-scheme: dark)")
    dark.addEventListener("change", update)
    return () => dark.removeEventListener("change", update)
  }, [s.settings.theme])
  useEffect(() => {
    if (skill && !offered.some((x) => x.id === skill)) pick("")
  }, [s.settings.disabled, s.settings.groups, mode, skill])
  useEffect(() => {
    let closed = false
    let id = 0
    const pulse = async () => {
      let delay = active ? 350 : busy ? 900 : 6500
      try {
        const r = await rpc<Pulse>("pulse", { sid: ready ? sid : "", after: latest.current })
        if (closed || currentId.current !== sid) return
        if (ready) append(r.events)
        if (r.moreEvents) delay = 30
        else if (active && !r.live) {
          await refresh()
          return
        }
        set((x) => ({
          ...x,
          live: r.live,
          engine: r.engine,
          memory: r.memory,
          transfer: r.transfer,
        }))
      } catch (e) {
        if (!closed) notify(messages(e))
      } finally {
        if (!closed) id = window.setTimeout(pulse, delay)
      }
    }
    id = window.setTimeout(pulse, busy ? 450 : sid ? 50 : active ? 200 : 5500)
    return () => {
      closed = true
      clearTimeout(id)
    }
  }, [sid, active, busy, ready, append, latest, refresh, notify])
  useEffect(() => {
    if (tail.current && body.current) body.current.scrollTop = body.current.scrollHeight
  }, [events, live?.partial, live?.stage, page, details])
  useEffect(() => {
    if (!input.current) return
    const area = input.current
    area.style.height = "auto"
    area.style.height = Math.min(164, area.scrollHeight) + "px"
  }, [text, page, sid, req])
  useEffect(() => {
    function keys(e: KeyboardEvent) {
      if (e.isComposing || e.keyCode === 229) return
      if (
        document.querySelector('.shop-dialog[open], [role="dialog"][aria-modal="true"]') &&
        !(e.ctrlKey && e.altKey && e.key === "F8")
      )
        return
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault()
        search(true)
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "n") {
        e.preventDefault()
        void loadSession("")
      }
      if (e.ctrlKey && e.altKey && e.key === "F8") stop()
      if (e.key === "Escape" && slash.length && e.target === input.current) write("")
    }
    document.addEventListener("keydown", keys)
    return () => document.removeEventListener("keydown", keys)
  })
  const del = (x: Session) =>
    confirmation(
      "删除这段会话？",
      "会话记录和撤销备份将永久移除。已生成的工作区文件保持原样。",
      async () => {
        if (await change("delete", { sid: x.id })) {
          drafts.current.delete(x.id)
          if (x.id === currentId.current) loadSession("", true)
        }
      },
      "删除会话",
    )
  const undo = (e: RecordItem) =>
    confirmation(
      "撤销文件更改？",
      "将恢复之前的内容，或移除本次新建的文件。若文件之后有过改动，将取消撤销。\n" + e.artifact,
      async () => {
        await change("undo", { sid, id: e.undoId }, "已撤销文件更改")
      },
      "撤销更改",
    )
  async function switchMode(next: Mode) {
    if (active || busy) return false
    if (mode === next) return true
    if (!(await change("prefs", { mode: next }))) return false
    setMode(next)
    setTarget(undefined)
    setSystem(false)
    if (next === "chat") {
      setRefs([])
      if (["desktop", "files", "research", "organize"].includes(skill)) pick("")
    }
    return true
  }
  function authorize(request?: string) {
    if (mode !== "write") return notify("需要先切换到工作区内修改。")
    if (target) return notify("指定窗口时，只启用该窗口的工具。")
    confirmation(
      "本轮启用系统工具？",
      "仅下一条任务可以请求使用已启用的 " +
        "PowerShell" +
        "、MCP、应用启动和桌面操作。这些操作具有当前账户权限，可能改变工作区外的文件或访问网络。每次操作前仍会展示内容，等待你确认。",
      () => {
        setSystem(true)
        if (request) {
          pick("")
          setRefs([])
          write(request)
        }
        setTimeout(() => input.current?.focus(), 0)
      },
      "仅本轮启用",
    )
  }
  async function suggestion(e: RecordItem) {
    if (active || busy) return notify("请等待当前任务结束。")
    if (e.suggest === "settings") {
      setFirstTab(2)
      setPage("settings")
      return
    }
    if (e.suggest === "system") {
      authorize(e.request)
      return
    }
    if (e.suggest && (await switchMode(e.suggest))) {
      setTarget(undefined)
      setSystem(false)
      setRefs([])
      pick("")
      write(e.request || "")
      setTimeout(() => input.current?.focus(), 0)
    }
  }
  async function reference(folder: boolean) {
    if (mode === "chat") return notify("请先切换到只读或工作区内修改。")
    if (target) return notify("请先移除当前指定窗口。")
    setBusy("reference")
    try {
      const path = await rpc<string>("reference", { sid, mode, folder })
      if (path) setRefs((prev) => [...new Set([...prev, path])])
    } catch (e) {
      notify(messages(e))
    } finally {
      setBusy("")
      input.current?.focus()
    }
  }
  async function chooseWindow() {
    if (mode === "chat") {
      notify("请先切换到只读或工作区内修改。")
      return
    }
    if (refs.length) {
      notify("指定窗口这一轮只使用桌面工具。请先移除文件引用。")
      return
    }
    if (target) {
      notify("请先移除当前指定窗口。")
      return
    }
    try {
      const list = await rpc<WindowRef[]>("windows")
      setFilter("")
      showWindows(list)
    } catch (e) {
      notify(messages(e))
    }
  }
  async function attach() {
    if (mode === "chat") return notify("请先切换到只读或工作区内修改。")
    if (target) {
      notify("请先移除当前指定窗口，再添加工作区文件。")
      return
    }
    try {
      const r = await rpc<{ items: FileItem[]; truncated: boolean }>("files", {
        sid,
      })
      setFilter("")
      showFiles(r.items.filter((x) => x.type === "file"))
    } catch (e) {
      notify(messages(e))
    }
  }
  function openFolder(path?: string) {
    void change("open", { sid, path })
  }
  const logActions = useLogActions({
    open: openFolder,
    undo,
    suggest: suggestion,
    source: async (seq, number) => {
      try {
        await rpc("source", { sid, seq, number })
      } catch (e) {
        notify(messages(e))
      }
    },
    retry: (prompt) => {
      write(prompt)
      input.current?.focus()
    },
  })
  const workspaceMenu = (
    <Pop
      label="工作区"
      align="right below"
      extra="workspace"
      button={
        <>
          <Folder size={16} />
          <span className="truncate" title={workspace}>
            {short(workspace)}
          </span>
          <ChevronDown size={13} />
        </>
      }
    >
      <div className="menu-caption">{workspace}</div>
      <ActionRow icon={<FolderOpen />} onClick={() => openFolder()}>
        在资源管理器中打开
      </ActionRow>
      <ActionRow
        icon={<FolderSymlink />}
        onClick={async () => {
          if (active) {
            notify("任务运行时无法切换工作区")
            return
          }
          const result = await change("workspace")
          if (result && result.workspace !== workspace) {
            if (sid) void loadSession("")
            setRefs([])
          }
        }}
      >
        {sid ? "新会话使用其他目录" : "选择工作区"}
      </ActionRow>
      <ActionRow
        icon={<History />}
        onClick={async () => {
          if (await change("defaultWorkspace")) void loadSession("")
        }}
      >
        回到默认工作区
      </ActionRow>
    </Pop>
  )
  const side = (
    <aside className={"side " + (fold ? "fold" : "")}>
      <div className="brand">
        <Logo size={30} />
        <strong>AgentHarness</strong>
      </div>
      <button className="new" onClick={() => loadSession("")}>
        <SquarePen size={17} />
        <span className="grow">新任务</span>
        <kbd>Ctrl N</kbd>
      </button>
      <nav>
        {links.map(([id, label, Icon]) => (
          <button
            className={page === id ? "on" : ""}
            key={id}
            onClick={() => (id === "search" ? search(true) : setPage(id))}
          >
            <Icon />
            <span className="grow">{label}</span>
            {id === "search" && <kbd>Ctrl K</kbd>}
          </button>
        ))}
      </nav>
      <div className="recent-label">最近会话</div>
      <div className="recent grow">
        {!visibleSessions.length && <p>暂无会话</p>}
        {visibleSessions.map((x) => (
          <div key={x.id} className={"session " + (x.id === sid && page === "task" ? "on" : "")}>
            <button className="session-main" onClick={() => loadSession(x.id)} title={x.title}>
              {x.id === live?.sid ? <span className="dot green" /> : !!x.pin ? <Pin /> : null}
              <span className="truncate">{x.title}</span>
            </button>
            <Pop label="会话操作" align="sideways" extra="sessionMore" button={<Ellipsis />}>
              <ActionRow onClick={() => edit(x)} icon={<Pencil />}>
                重命名
              </ActionRow>
              <ActionRow onClick={() => change("edit", { ...x, sid: x.id, pin: !x.pin })} icon={<Pin />}>
                {x.pin ? "取消置顶" : "置顶"}
              </ActionRow>
              <ActionRow onClick={() => del(x)} icon={<Trash2 />}>
                删除会话
              </ActionRow>
            </Pop>
          </div>
        ))}
        {s.moreSessions && (
          <button type="button" className="tiny more-records" onClick={() => search(true)}>
            查看全部会话
            <ChevronRight />
          </button>
        )}
      </div>
      <div className="side-bottom">
        <button className="resource" onClick={() => setPage("models")} title="模型与内存">
          <div className="inline">
            <Cpu size={16} />
            <span className="grow">系统内存</span>
            <span className="metric">
              {((s.memory.total - s.memory.free) / 1073741824).toFixed(1)} / {gb(s.memory.total)}
            </span>
          </div>
          <div className="meter">
            <div
              style={{
                width: ((s.memory.total - s.memory.free) / s.memory.total) * 100 + "%",
              }}
            />
          </div>
        </button>
        <button
          aria-label="设置"
          className={"nav-setting " + (page === "settings" ? "on" : "")}
          onClick={() => {
            setFirstTab(0)
            setPage("settings")
          }}
        >
          <Settings2 />
          设置
          <span className="grow" />
          <span className="version">v{version}</span>
        </button>
      </div>
    </aside>
  )
  const composer = (
    <div className={"compose " + (sid ? "small" : "")}>
      {slash.length > 0 && (
        <div className="popup slash">
          <div className="menu-caption">选择技能</div>
          {slash.map((x) => (
            <ActionRow
              key={x.id}
              icon={<SkillIcon name={x.id} />}
              right={<small>/{x.id}</small>}
              onClick={() => chooseSkill(x)}
            >
              {x.name}
            </ActionRow>
          ))}
        </div>
      )}
      {(skill || refs.length > 0 || target || system) && (
        <div className="chips">
          {system && (
            <button className="system-chip" aria-label="取消本轮系统工具" onClick={() => setSystem(false)}>
              <ShieldCheck /> 本轮系统工具 <X />
            </button>
          )}
          {target && (
            <button
              className="window-chip"
              title={target.title}
              aria-label="移除指定窗口"
              onClick={() => setTarget(undefined)}
            >
              <AppWindow />
              <span className="truncate">仅此窗口 · {target.title}</span>
              <X />
            </button>
          )}
          {skill && (
            <button onClick={() => pick("")}>
              <Blocks />
              {used.find((x) => x.id === skill)?.name}
              <X />
            </button>
          )}
          {refs.map((r) => (
            <button key={r} title={r} onClick={() => setRefs(refs.filter((x) => x !== r))}>
              <FileText />
              {short(r)}
              <X />
            </button>
          ))}
        </div>
      )}
      <textarea
        aria-label="任务描述"
        ref={input}
        disabled={running || busy === "send"}
        rows={1}
        value={text}
        onChange={(e) => write(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) {
            e.preventDefault()
            void send()
          }
        }}
        placeholder={
          running
            ? "任务执行中…"
            : target
              ? "描述要在这个窗口内完成的操作…"
              : sid
                ? "继续输入下一步要求…"
                : mode === "chat"
                  ? "说说想聊什么，或粘贴需要处理的文字…"
                  : "描述任务，自动匹配技能。输入 / 手动选择…"
        }
      />
      <div className="compose-controls">
        <Pop label="添加上下文" extra="plus" disabled={active || !!busy} button={<Plus />}>
          {mode !== "chat" && !target && (
            <>
              <ActionRow icon={<FileText />} onClick={() => reference(false)}>
                选择本机文件
              </ActionRow>
              <ActionRow icon={<FolderOpen />} onClick={() => reference(true)}>
                选择本机文件夹
              </ActionRow>
              <ActionRow icon={<Paperclip />} onClick={attach}>
                引用工作区文件
              </ActionRow>
            </>
          )}
          {mode !== "chat" && s.settings.groups.includes("web") && !target && (
            <ActionRow
              icon={<Globe2 />}
              onClick={() => {
                pick("")
                write(text.startsWith("联网搜索") ? text : "联网搜索 " + text)
                input.current?.focus()
              }}
            >
              {s.settings.searchMode === "deep" ? "深度调研 · DeepSeek" : "智能搜索 · Brave"}
            </ActionRow>
          )}
          {mode !== "chat" && s.settings.groups.includes("desktop") && !target && (
            <ActionRow
              icon={<AppWindow />}
              onClick={chooseWindow}
              detail={mode === "read" ? "只查看所选窗口" : "本轮只使用所选窗口的工具"}
            >
              指定窗口
            </ActionRow>
          )}
          <ActionRow
            icon={<Blocks />}
            onClick={() => {
              write("/")
              input.current?.focus()
            }}
          >
            选择技能
          </ActionRow>
          {mode === "write" && !target && (
            <ActionRow
              active={system}
              icon={<ShieldCheck />}
              onClick={() => (system ? setSystem(false) : authorize())}
              detail="命令、MCP 与桌面操作，逐次确认"
            >
              本轮系统工具
            </ActionRow>
          )}
        </Pop>
        <Pop
          label="选择模型"
          extra="model-select"
          disabled={active}
          button={
            <>
              <Box />
              <span className="truncate">{current?.name || "选择本地模型"}</span>
              <ChevronDown size={14} />
            </>
          }
        >
          <div className="menu-caption">本地模型</div>
          {s.models.map((m) => (
            <ActionRow
              key={m.id}
              icon={<Box />}
              detail={m.quant + " · " + gb(m.bytes)}
              active={m.id === current?.id}
              onClick={() => change("select", { id: m.id })}
            >
              {m.name}
            </ActionRow>
          ))}
          <ActionRow icon={<Plus />} onClick={() => setPage("models")}>
            管理模型
          </ActionRow>
        </Pop>
        <div className="grow" />
        <Pop
          label="执行权限"
          align="right"
          disabled={active}
          extra="mode-select"
          button={
            <>
              <ModeIcon />
              {modes[mode][0]}
              <ChevronDown size={13} />
            </>
          }
        >
          {(Object.keys(modes) as Mode[]).map((k) => {
            const I = modeIcons[k]
            return (
              <ActionRow
                key={k}
                icon={<I />}
                detail={
                  k === "chat"
                    ? modes[k][1]
                    : modes[k][1].replace(
                        "、搜索网页",
                        s.settings.groups.includes("web") ? "、搜索网页" : "，网页工具已关闭",
                      )
                }
                active={mode === k}
                onClick={() => void switchMode(k)}
              >
                {modes[k][0]}
              </ActionRow>
            )
          })}
        </Pop>
        {running ? (
          <button className="send stop" aria-label="停止任务" title="停止任务" onClick={stop}>
            <Square fill="currentColor" size={14} />
          </button>
        ) : (
          <button
            className="send"
            onClick={send}
            aria-label="发送任务"
            title="发送任务 · Enter"
            disabled={!text.trim() || !!busy || active || !ready}
          >
            <ArrowUp size={20} />
          </button>
        )}
      </div>
    </div>
  )
  const lowMemory =
    current && !active && !s.engine.ready && !s.engine.loading && s.memory.free < current.bytes + 400000000
  const lighter = lowMemory
    ? s.models
        .filter((m) => m.id !== current.id && m.bytes < current.bytes * 0.82)
        .sort((a, b) => a.bytes - b.bytes)[0]
    : undefined
  const welcome = (
    <div className="welcome">
      <div className="start">
        <div className="hero">
          <Landscape />
          <div className="intro">
            <h1>今天想完成什么？</h1>
            <p>
              {current ? "本机推理，按任务与权限自动匹配技能。" : "去模型商店下载，或导入已有的 GGUF 模型。"}
            </p>
          </div>
        </div>
        {composer}
        {lowMemory && (
          <div className="memory-hint">
            <Cpu size={15} />
            <span>当前可用内存 {gb(s.memory.free)}，加载可能较慢。</span>
            {lighter ? (
              <button
                className="truncate"
                title={lighter.name}
                disabled={!!busy}
                onClick={() => change("select", { id: lighter.id }, "已选择 " + lighter.name)}
              >
                切换到 {lighter.label || lighter.name}
              </button>
            ) : (
              <button onClick={() => setPage("models")}>查看模型</button>
            )}
          </div>
        )}
        {!current && (
          <div className="actions">
            <button className="import-link" onClick={() => setPage("shop")}>
              <Store /> 逛模型商店
            </button>
            <button className="import-link" onClick={() => setPage("models")}>
              <Plus /> 导入本地模型
            </button>
          </div>
        )}
        <div className="quick-head">
          <span className="grow">快捷任务</span>
          {mode !== "chat" && (
            <>
              <button
                disabled={active || !!busy}
                onClick={() =>
                  confirmation(
                    "创建示例工作区？",
                    "在你的用户目录下新建一个独立文件夹，放入虚构的销售记录和说明文件。切换到该目录后，你可以直接发送一条表格分析任务。",
                    async () => {
                      if (await change("sample")) {
                        await loadSession("")
                        setTarget(undefined)
                        pick("")
                        write("请统计 销售记录.csv 的金额合计，列出依据并告诉我总额。")
                      }
                    },
                    "创建示例",
                  )
                }
              >
                试用示例
              </button>
              <span className="quick-divider" />
            </>
          )}
          <button onClick={() => setPage("skills")}>
            全部技能
            <ChevronRight />
          </button>
        </div>
        <div
          className="quick"
          style={{
            gridTemplateColumns: "repeat(" + Math.max(samples.length, 1) + ",minmax(0,1fr))",
          }}
        >
          {samples.map(([id, t, desc]) => {
            const item = used.find((x) => x.id === id)
            return (
              item && (
                <button key={id} onClick={() => startSkill(item)}>
                  <div className="inline">
                    <SkillIcon name={id} />
                    <b>{t}</b>
                    <ArrowUpRight className="go" />
                  </div>
                  <p>{desc}</p>
                </button>
              )
            )
          })}
        </div>
      </div>
    </div>
  )
  const chat = (
    <div className="chat">
      <div
        className="feed"
        ref={body}
        onScroll={(e) => {
          const el = e.currentTarget
          const distance = el.scrollHeight - el.scrollTop - el.clientHeight
          tail.current = distance < 95
          setJump(distance > 240)
        }}
      >
        <div className="thread">
          {timeline.error && <p role="alert">{timeline.error}</p>}
          {!timeline.error && !ready && <p role="status">正在读取会话…</p>}
          {(timeline.more || timeline.error) && (
            <button
              className="tiny more-records"
              type="button"
              disabled={timeline.loading}
              onClick={timeline.older}
            >
              {timeline.loading ? "正在读取…" : timeline.error ? "重试" : "加载更早的消息"}
            </button>
          )}
          <Transcript sid={sid} events={events} stats={stats} actions={logActions} />
          {running && live && !req && <Active live={live} />}
        </div>
        {jump && (
          <div className="jump-box">
            <button
              className="jump-latest"
              onClick={() => {
                tail.current = true
                if (body.current) body.current.scrollTop = body.current.scrollHeight
                setJump(false)
              }}
            >
              <ArrowDown size={14} />
              回到最新
            </button>
          </div>
        )}
      </div>
      <div className="dock">
        {req ? (
          <ConfirmAction
            req={req}
            decide={(allow) => {
              void change("approve", { sid, token: req.token, allow })
            }}
          />
        ) : (
          composer
        )}
        <div className="hint">
          {req
            ? "只允许你认可的操作。拒绝将立即停止此任务。"
            : running
              ? s.hotkey
                ? "Ctrl + Alt + F8 可随时停止任务"
                : "点击停止按钮可中断任务"
              : "Enter 发送  ·  Shift + Enter 换行"}
        </div>
      </div>
    </div>
  )
  const inspector = (
    <aside className="inspect">
      <div className="inline">
        <h3 className="grow">执行记录</h3>
        <button className="icon" aria-label="关闭记录" onClick={() => showDetails(false)}>
          <X />
        </button>
      </div>
      <div className="summary">
        <b>{stats.count} 次操作</b>
        <p>
          {stats.total.toLocaleString()} tokens · {stats.time.toFixed(1)} 秒推理
        </p>
      </div>
      <h4>{timeline.more ? "已载入的记录" : "本次会话"}</h4>
      {timeline.more && (
        <button className="tiny" disabled={timeline.loading} onClick={timeline.older}>
          加载更早的记录
        </button>
      )}
      {events
        .filter((x) => ["tool", "undo"].includes(x.kind))
        .map((e) => (
          <div key={e.seq} className="ledger">
            <span className={"dot " + (e.ok === false ? "red" : "green")} />
            <span className="grow">{e.label || "撤销文件"}</span>
            <small>{when(e.ts)}</small>
          </div>
        ))}
      {!stats.count && <p>尚无工具调用</p>}
      <h4>生成与修改</h4>
      {events
        .filter((x) => x.artifact && !undone.has(x.undoId!))
        .map((e) => (
          <button className="tiny" key={e.seq} onClick={() => openFolder(e.artifact)}>
            <FileText />
            <span className="truncate">{e.artifact}</span>
          </button>
        ))}
    </aside>
  )
  return (
    <div className="app" data-application="">
      {side}
      <main>
        <header>
          <button className="icon" title="切换侧栏" aria-label="切换侧栏" onClick={() => setFold(!fold)}>
            <PanelLeft />
          </button>
          <span className="divider" />
          <span className="crumb truncate">
            {page === "task" ? selected?.title || "新任务" : pageNames[page]}
          </span>
          <div className="grow" />
          {page === "task" && workspaceMenu}
          <span className="local-tag" title={engineDetail(s)}>
            <span className="dot green" />
            {s.engine.loading
              ? s.engine.phase || "加载模型"
              : s.engine.ready
                ? s.engine.backend === "vulkan"
                  ? "本地 · GPU"
                  : "本地 · CPU"
                : "本地模式"}
          </span>
          {sid && page === "task" && (
            <button
              className={"icon " + (details ? "on" : "")}
              aria-label="执行记录"
              title="执行记录"
              onClick={() => showDetails(!details)}
            >
              <PanelRight />
            </button>
          )}
        </header>
        {live && (!running || page !== "task") && (
          <button className="return-live" onClick={() => loadSession(live.sid)}>
            <Activity />
            {live.stage} · 返回任务
            <ChevronRight />
          </button>
        )}
        {s.transfer && page !== "shop" && (
          <button className="return-live" onClick={() => setPage("shop")}>
            <Store />
            {s.transfer.stage} · {Math.floor((100 * s.transfer.current) / s.transfer.total)}% · 返回模型商店{" "}
            <ChevronRight />
          </button>
        )}
        <div className="content">
          <Market
            {...common}
            visible={page === "shop"}
            library={() => setPage("models")}
            settings={() => {
              setFirstTab(1)
              setPage("settings")
            }}
          />
          {page === "task" ? (
            sid ? (
              chat
            ) : (
              welcome
            )
          ) : page === "shop" ? null : (
            <div className="scroll-page" key={page}>
              {page === "models" ? (
                <Models {...common} shop={() => setPage("shop")} />
              ) : page === "skills" ? (
                <Skills {...common} start={startSkill} />
              ) : (
                <Settings {...common} firstTab={firstTab} />
              )}
            </div>
          )}
          {details && sid && page === "task" && inspector}
        </div>
      </main>
      {find && <SessionFinder close={() => search(false)} open={loadSession} />}
      {rename && (
        <Modal title="重命名会话" close={() => edit(undefined)}>
          <input
            autoFocus
            value={rename.title}
            onChange={(e) => edit({ ...rename, title: e.target.value })}
          />
          <div className="actions end">
            <button
              className="btn primary"
              onClick={async () => {
                if (await change("edit", { ...rename, sid: rename.id })) edit(undefined)
              }}
            >
              保存
            </button>
          </div>
        </Modal>
      )}
      {targets && (
        <Modal title="指定窗口" close={() => showWindows(undefined)}>
          <p>本轮只启用所选窗口的桌面工具。只读时可以查看，操作时逐次确认。其余窗口标题只在此处显示。</p>
          <input
            autoFocus
            placeholder="搜索窗口标题"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
          <div className="search-list">
            {targets
              .filter((x) => x.title.toLowerCase().includes(filter.toLowerCase()))
              .map((x) => (
                <ActionRow
                  key={x.id}
                  icon={<AppWindow />}
                  right={<small>PID {x.pid}</small>}
                  onClick={() => {
                    pick("")
                    setSystem(false)
                    setTarget(x)
                    showWindows(undefined)
                    input.current?.focus()
                  }}
                >
                  <span className="truncate" title={x.title}>
                    {x.title}
                  </span>
                </ActionRow>
              ))}
            {!targets.length && <p>没有找到可操作的窗口。请先打开目标应用。</p>}
          </div>
        </Modal>
      )}
      {files && (
        <Modal title="引用文件" close={() => showFiles(undefined)}>
          <p title={workspace}>从 {short(workspace)} 选取相对路径，模型通过只读工具查看文件。</p>
          <input
            autoFocus
            placeholder="搜索文件名"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
          <div className="search-list">
            {files
              .filter((x) => x.path.toLowerCase().includes(filter.toLowerCase()))
              .map((x) => (
                <ActionRow
                  key={x.path}
                  icon={<FileText />}
                  active={refs.includes(x.path)}
                  onClick={() => {
                    setRefs([...new Set([...refs, x.path])])
                    showFiles(undefined)
                    input.current?.focus()
                  }}
                >
                  {x.path}
                </ActionRow>
              ))}
            {!files.length && <p>目录中暂无可引用的文件。可通过右上角选择其他工作区。</p>}
          </div>
        </Modal>
      )}
      {confirm && (
        <Modal title={confirm.title} close={() => ask(undefined)}>
          <p className="preserve">{confirm.body}</p>
          <div className="actions end">
            <button className="btn" onClick={() => ask(undefined)}>
              取消
            </button>
            <button
              className="btn warn"
              onClick={() => {
                confirm.ok()
                ask(undefined)
              }}
            >
              {confirm.label}
            </button>
          </div>
        </Modal>
      )}
      {toast && (
        <button className="toast" onClick={() => say("")}>
          {toast}
          <X />
        </button>
      )}
    </div>
  )
}

const root = createRoot(document.getElementById("root")!)
function Splash({ error }: { error?: string }) {
  return (
    <div className="splash">
      <Logo size={42} />
      <h2>AgentHarness</h2>
      {error ? (
        <>
          <p>{error}</p>
          <button className="btn" onClick={boot}>
            重试
          </button>
        </>
      ) : (
        <span className="spinner" />
      )}
    </div>
  )
}
let connecting = false
async function boot() {
  if (connecting) return
  connecting = true
  try {
    const state = await rpc<State>("state")
    root.render(<Desk initial={state} />)
  } catch (e) {
    connecting = false
    root.render(<Splash error={messages(e)} />)
  }
}
root.render(<Splash />)
if ((window as any).pywebview?.api?.rpc) void boot()
else {
  window.addEventListener("pywebviewready", boot, { once: true })
  setTimeout(() => {
    if (!connecting) void boot()
  }, 6000)
}
