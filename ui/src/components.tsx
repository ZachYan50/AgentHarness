import { memo, useEffect, useRef, useState, type ReactNode } from "react"
import {
  Blocks,
  ArrowUpRight,
  ChartNoAxesCombined,
  ChevronRight,
  Check,
  CircleAlert,
  CircleCheck,
  CodeXml,
  Copy,
  FileText,
  Folder,
  FolderOpen,
  FolderTree,
  Globe2,
  Languages,
  PenTool,
  Layers,
  LockKeyhole,
  MessageSquare,
  Monitor,
  MousePointer2,
  PencilLine,
  ShieldCheck,
  SquareTerminal,
  TextSearch,
  Undo2,
  X,
} from "lucide-react"
import Markdown from "react-markdown"
import remarkGfm from "remark-gfm"
import {
  messages,
  rpc,
  pretty,
  when,
  modes,
  type Mode,
  type RecordItem,
  type Approval,
  type Live,
} from "./types"
import { Logo } from "./Art"

export const skillIcons: Record<string, typeof Blocks> = {
  files: TextSearch,
  writing: PenTool,
  translate: Languages,
  data: ChartNoAxesCombined,
  organize: FolderTree,
  desktop: Monitor,
  research: Globe2,
  report: FileText,
  code: CodeXml,
}
export const modeIcons: Record<Mode, typeof Blocks> = {
  chat: MessageSquare,
  read: LockKeyhole,
  write: PencilLine,
}
export function SkillIcon({ name }: { name: string }) {
  const Icon = skillIcons[name] || Blocks
  return (
    <i className={"skill-icon " + name}>
      <Icon size={19} />
    </i>
  )
}
export function Modal({
  title,
  children,
  close,
  wide = false,
}: {
  title: string
  children: ReactNode
  close: () => void
  wide?: boolean
}) {
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation()
        close()
      }
    }
    document.addEventListener("keydown", handler, true)
    return () => document.removeEventListener("keydown", handler, true)
  }, [close])
  return (
    <div
      className="backdrop"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) close()
      }}
    >
      <section className={"modal " + (wide ? "wide" : "")} role="dialog" aria-modal="true" aria-label={title}>
        <div className="modal-title">
          <h3>{title}</h3>
          <button className="icon" onClick={close} aria-label="关闭">
            <X />
          </button>
        </div>
        {children}
      </section>
    </div>
  )
}
export function Pop({
  button,
  children,
  label,
  disabled = false,
  align = "left",
  extra = "",
}: {
  button: ReactNode
  children: ReactNode
  label: string
  disabled?: boolean
  align?: string
  extra?: string
}) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    function outside(e: MouseEvent) {
      if (!ref.current?.contains(e.target as Node)) setOpen(false)
    }
    function esc(e: KeyboardEvent) {
      if (e.key === "Escape") setOpen(false)
    }
    document.addEventListener("mousedown", outside)
    document.addEventListener("keydown", esc)
    return () => {
      document.removeEventListener("mousedown", outside)
      document.removeEventListener("keydown", esc)
    }
  }, [open])
  return (
    <div ref={ref} className={"pop " + extra}>
      <button
        type="button"
        className={"pop-trigger " + (open ? "on" : "")}
        aria-label={label}
        title={label}
        aria-expanded={open}
        disabled={disabled}
        onClick={() => setOpen(!open)}
      >
        {button}
      </button>
      {open && (
        <div className={"popup " + align} onClick={() => setOpen(false)}>
          {children}
        </div>
      )}
    </div>
  )
}
export function ActionRow({
  children,
  right,
  detail,
  icon,
  active,
  onClick,
}: {
  children: ReactNode
  detail?: string
  right?: ReactNode
  icon?: ReactNode
  active?: boolean
  onClick: () => void
}) {
  return (
    <button className={"menu-row " + (active ? "selected" : "")} onClick={onClick}>
      {icon}
      <span className="grow">
        {children}
        {detail && <small>{detail}</small>}
      </span>
      {right || (active && <Check size={16} />)}
    </button>
  )
}
export function Switch({
  value,
  onChange,
  label,
}: {
  value: boolean
  onChange: (v: boolean) => void
  label: string
}) {
  return (
    <button
      role="switch"
      aria-label={label}
      aria-checked={value}
      className="switch"
      onClick={() => onChange(!value)}
    >
      <span />
    </button>
  )
}
export function CopyButton({ text }: { text: string }) {
  const [ok, setOk] = useState(false)
  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
    } catch {
      const el = document.createElement("textarea")
      el.value = text
      document.body.append(el)
      el.select()
      document.execCommand("copy")
      el.remove()
    }
    setOk(true)
    setTimeout(() => setOk(false), 1600)
  }
  return (
    <button className="tiny" title="复制" aria-label="复制" onClick={copy}>
      {ok ? <Check /> : <Copy />}
      {ok && "已复制"}
    </button>
  )
}
export const Rich = memo(function Rich({ text }: { text: string }) {
  return (
    <div className="rich">
      <Markdown
        remarkPlugins={[remarkGfm]}
        skipHtml
        components={{
          img: ({ alt }) => <span>{alt || "图片"}</span>,
          a: ({ href, children }) => (
            <span>
              {children} {href && <code>{href}</code>}
            </span>
          ),
          pre: ({ children }) => <pre>{children}</pre>,
        }}
      >
        {text}
      </Markdown>
    </div>
  )
})

function ToolDetails({ sid, e, children }: { sid: string; e: RecordItem; children: ReactNode }) {
  const [expanded, setExpanded] = useState(false)
  const [detail, setDetail] = useState<Pick<RecordItem, "args" | "result" | "preview">>()
  const [error, setError] = useState("")
  useEffect(() => {
    if (!expanded || detail) return
    let ignore = false
    setError("")
    rpc<Pick<RecordItem, "args" | "result" | "preview">>("toolDetail", { sid, seq: e.seq })
      .then((data) => {
        if (!ignore) setDetail(data)
      })
      .catch((reason) => {
        if (!ignore) setError(messages(reason))
      })
    return () => {
      ignore = true
    }
  }, [expanded, detail, sid, e.seq])
  return (
    <details onToggle={(event) => setExpanded(event.currentTarget.open)}>
      {children}
      {expanded && (
        <div className="tool-detail">
          {detail ? (
            <>
              <label>调用参数</label>
              <pre>{pretty(detail.args)}</pre>
              <label>执行结果 · {e.ms} ms</label>
              <pre>{pretty(detail.result)}</pre>
              {detail.preview && (
                <>
                  <label>更改记录</label>
                  <pre>{detail.preview}</pre>
                </>
              )}
            </>
          ) : (
            <p role="status">{error || "正在读取详情…"}</p>
          )}
        </div>
      )}
    </details>
  )
}

function toolIcon(name = "") {
  if (name.includes("shell")) return SquareTerminal
  if (name.includes("browser") || name === "web_search" || name.startsWith("read_webpage")) return Globe2
  if (name.includes("window") || name.includes("desktop")) return MousePointer2
  if (name === "list_files") return Folder
  if (name === "search_text" || name === "find_files") return TextSearch
  if (name.includes("sheet")) return ChartNoAxesCombined
  return FileText
}
export function Entry({
  sid,
  e,
  undone,
  open,
  undo,
  source,
  suggest,
  retry,
  stats,
}: {
  sid: string
  e: RecordItem
  undone: Set<string>
  open: (p: string) => void
  undo: (item: RecordItem) => void
  source: (seq: number, id: number) => void
  suggest: (e: RecordItem) => void
  retry: () => void
  stats?: { n: number; speed: number }
}) {
  const ToolIcon = toolIcon(e.name)
  switch (e.kind) {
    case "user":
      return (
        <div className="user-entry">
          <div>{e.text}</div>
          <small>
            {e.mode && modes[e.mode] ? modes[e.mode][0] + " · " : ""}
            {e.system ? "本轮系统工具 · " : ""}
            {e.model} · {when(e.ts)}
          </small>
        </div>
      )
    case "answer":
      return (
        <div className="answer">
          <div className="who">
            <Logo size={24} />
            AgentHarness
            {e.computed && !e.suggest && !e.incomplete && (
              <small>
                {e.sources?.length && !e.text?.startsWith("已保存")
                  ? "原文核验"
                  : e.text?.startsWith("当前")
                    ? "权限说明"
                    : "本机核验"}
              </small>
            )}
            {e.incomplete && <small>{e.suggest ? "权限受限" : "未完成"}</small>}
          </div>
          <Rich text={e.text || ""} />
          {e.sources && e.sources.length > 0 && (
            <div className="citations">
              <div className="source-label">
                <Globe2 /> 参考来源 · {e.sources.length}
              </div>
              <div className="source-links">
                {e.sources.map((item) => {
                  let host = ""
                  try {
                    host = new URL(item.url).hostname.replace(/^www\./, "")
                  } catch {
                    return null
                  }
                  return (
                    <button
                      key={item.id}
                      type="button"
                      className="source-link"
                      title={item.title + "\n" + item.url}
                      onClick={() => source(e.seq, item.id)}
                    >
                      <span className="source-num">{item.id}</span>
                      <span className="source-body">
                        <span className="truncate">{item.title}</span>
                        <small className="truncate">
                          {host} · {item.provider} · {item.read ? "已读原文" : "搜索摘要"}
                        </small>
                      </span>
                      <ArrowUpRight />
                    </button>
                  )
                })}
              </div>
            </div>
          )}
          {e.suggest && ["read", "write", "system", "settings"].includes(e.suggest) && (
            <button className="btn suggest" onClick={() => suggest(e)}>
              {e.suggest === "settings"
                ? "查看工具设置"
                : e.suggest === "system"
                  ? "查看本轮授权说明"
                  : "切换到" + modes[e.suggest][0] + "并填回任务"}
              <ChevronRight />
            </button>
          )}
          {e.truncated && <small>达到输出上限，可以要求继续回答。</small>}
          <div className="answer-footer">
            <CopyButton
              text={
                (e.text || "") +
                (e.sources?.length
                  ? "\n\n参考来源\n" +
                    e.sources.map((x) => "[" + x.id + "] " + x.title + " " + x.url).join("\n")
                  : "")
              }
            />
            {stats && (
              <span>
                {stats.n.toLocaleString()} tokens · {stats.speed.toFixed(1)} tok/s
              </span>
            )}
          </div>
        </div>
      )
    case "tool": {
      return (
        <div className="tool-entry">
          <ToolDetails sid={sid} e={e}>
            <summary>
              <ToolIcon />
              <b>{e.label}</b>
              <span className="truncate">{e.summary}</span>
              {e.approved && <small>已授权</small>}
              {e.ok ? <CircleCheck className="good" /> : <CircleAlert className="bad" />}
              <ChevronRight className="rotate" />
            </summary>
          </ToolDetails>
          {e.artifact && (
            <div className="artifact">
              <FileText />
              <span className="truncate">{e.artifact}</span>
              {e.undoId && undone.has(e.undoId) ? (
                <small>已撤销</small>
              ) : (
                <>
                  <button className="tiny" onClick={() => open(e.artifact!)}>
                    <FolderOpen /> 位置
                  </button>
                  <button className="tiny" onClick={() => undo(e)}>
                    <Undo2 /> 撤销
                  </button>
                </>
              )}
            </div>
          )}
        </div>
      )
    }
    case "skill":
      return (
        <div className="trail">
          <Layers />{" "}
          {e.via === "model"
            ? "本地模型自动选择"
            : e.automatic
              ? "自动选择"
              : e.automatic === false
                ? "指定技能"
                : "已加载"}{" "}
          · {e.name}
        </div>
      )
    case "undo":
      return (
        <div className="trail">
          <Undo2 /> 已撤销对 {e.path} 的更改
        </div>
      )
    case "note":
    case "stop":
    case "error":
      return (
        <div className={"line-note " + e.kind}>
          {e.kind === "error" ? <CircleAlert /> : <CircleCheck />}
          <span>{e.text}</span>
          {e.kind === "error" && (
            <button className="tiny" onClick={retry}>
              重新编辑
            </button>
          )}
        </div>
      )
  }
  return null
}
export function Active({ live }: { live: Live }) {
  const [t, setT] = useState(Date.now())
  useEffect(() => {
    const id = setInterval(() => setT(Date.now()), 1000)
    return () => clearInterval(id)
  }, [])
  return (
    <div className="live">
      <div className="who">
        <span className="spinner" />
        {live.stage}
        <small>
          {live.step > 0 && "第 " + live.step + " 步 · "}
          {Math.max(0, Math.floor((t - live.started) / 1000))} 秒
        </small>
      </div>
      {live.partial && <Rich text={live.partial} />}
    </div>
  )
}
const fieldNames: Record<string, string> = {
  workspace: "工作区",
  existing: "已存在",
  path: "文件",
  destination: "移至",
  command: "命令",
  name: "名称",
  text: "输入内容",
  old: "原文",
  new: "替换为",
  content: "写入内容",
  rows: "表格内容",
  window: "窗口编号",
  title: "窗口标题",
  pid: "进程编号",
  url: "网址",
  page: "当前页面",
  target: "目标控件",
  id: "控件编号",
  key: "按键",
  cwd: "工作目录",
  action: "操作",
  sheet: "工作表",
  server: "服务",
  tool: "工具",
  method: "工具名",
  arguments: "参数",
}
const actions: Record<string, string> = {
  type: "键盘输入",
  click: "点击",
  right_click: "右键点击",
  double_click: "双击",
  scroll: "滚动",
  key: "快捷键",
  focus: "激活窗口",
  back: "后退",
  enter: "回车",
  fill: "填写",
  select: "选择",
}
function Fields({ data }: { data: unknown }) {
  if (!data || typeof data !== "object") return null
  return (
    <dl className="fields">
      {Object.entries(data).map(([key, v]) => (
        <div key={key}>
          <dt>{fieldNames[key] || key}</dt>
          <dd>
            {typeof v === "boolean"
              ? v
                ? "是"
                : "否"
              : key === "action"
                ? actions[v] || v
                : typeof v === "string"
                  ? v
                  : pretty(v)}
          </dd>
        </div>
      ))}
    </dl>
  )
}
export function ConfirmAction({ req, decide }: { req: Approval; decide: (yes: boolean) => void }) {
  const high = ["powershell", "mcp_list", "mcp_call", "desktop_action"].includes(req.name)
  return (
    <div className="approval">
      <div className="approval-head">
        <ShieldCheck size={19} />
        需要授权 · {req.label}
      </div>
      <div className="approval-body">
        <p>{req.warning}</p>
        <Fields data={req.target} />
        <Fields data={req.args} />
        {req.preview && req.name !== "move_file" && req.name !== "write_sheet" && (
          <details open={req.name === "edit_text"}>
            <summary>比较更改</summary>
            <pre className="diff">
              {req.preview.split("\n").map((line, index) => (
                <span
                  key={index}
                  className={line.startsWith("+") ? "insert" : line.startsWith("-") ? "drop" : ""}
                >
                  {line + "\n"}
                </span>
              ))}
            </pre>
          </details>
        )}
      </div>
      <div className="actions">
        <button className="btn" onClick={() => decide(false)}>
          拒绝并停止
        </button>
        <button className={"btn " + (high ? "warn" : "primary")} onClick={() => decide(true)}>
          仅允许这一次
        </button>
      </div>
    </div>
  )
}
