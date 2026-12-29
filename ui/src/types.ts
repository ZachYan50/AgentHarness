export type Mode = "chat" | "read" | "write"
export type Page = "task" | "models" | "shop" | "skills" | "settings"
export type Model = {
  name: string
  id: string
  path: string
  revision: string
  links: number
  projectLink: string | null
  external: boolean
  params: number
  bytes: number
  context: number
  arch: string
  label: string
  quant: string
  mm?: string
  missingProjector?: string
  vision: boolean
  template: boolean
}
export type Skill = {
  id: string
  name: string
  description: string
  body: string
  prompt: string
  builtin: boolean
  triggers?: string[]
}
export type Server = { name: string; command: string; args: string[] }
export type Prefs = {
  modelLimit: number
  searchMode: "smart" | "deep"
  braveSafe: "moderate" | "strict" | "off"
  mode: Mode
  autoNew: boolean
  theme: "light" | "dark" | "system"
  acceleration: "auto" | "cpu"
  threads: number
  ctx: number
  steps: number
  output: number
  temperature: number
  memory: string
  groups: string[]
  disabled: string[]
  idle: number
  servers: Server[]
  apps: { name: string; path: string }[]
}
export type Session = {
  id: string
  workspace: string
  updated: number
  pin: number
  title: string
}
export type RecordItem = {
  seq: number
  ts: number
  kind: string
  text?: string
  mode?: Mode
  turn?: string
  model?: string
  skill?: string
  label?: string
  name?: string
  args?: string
  ok?: boolean
  result?: string
  preview?: string
  artifact?: string
  undoId?: string
  ms?: number
  approved?: boolean
  inputs?: number
  outputs?: number
  speed?: number
  elapsed?: number
  path?: string
  truncated?: boolean
  computed?: boolean
  incomplete?: boolean
  automatic?: boolean
  via?: string
  summary?: string
  system?: boolean
  sources?: {
    id: number
    title: string
    url: string
    read: boolean
    provider: string
  }[]
  suggest?: "settings" | "read" | "write" | "system"
  request?: string
}
export type Approval = {
  token: string
  warning: string
  name: string
  label: string
  args: Record<string, unknown>
  target?: unknown
  preview?: string
}
export type Live = {
  sid: string
  turn: string
  stage: string
  partial: string
  step: number
  limit: number
  started: number
  model: string
  pending?: Approval
}
export type Pulse = {
  transfer?: { rate?: number; stage: string; current: number; total: number; name: string; repo: string }
  engine: {
    available: boolean
    loaded?: string
    ready: boolean
    loading: boolean
    phase: string
    backend: "cpu" | "vulkan" | null
    device: string
    shared: boolean
    layers: number
    layerTotal: number
    reason: string
  }
  memory: { free: number; total: number; threads: number }
  live?: Live
  moreEvents?: boolean
  events: RecordItem[]
}
export type State = Omit<Pulse, "events"> & {
  platform?: "windows"
  models: Model[]
  selected: string
  workspace: string
  folder: string
  errors: { path: string; error: string }[]
  skills: Skill[]
  settings: Prefs
  moreSessions: boolean
  sessions: Session[]
  searchKeys: Record<"Brave" | "DeepSeek", boolean>
  hotkey: boolean
}
export function engineDetail({ engine: e, settings }: State): string {
  if (!e.available) return "找不到推理引擎，请恢复完整的应用目录。"
  if (e.loading) {
    if (e.phase === "切换到 CPU") return [e.reason, "正在切换到 CPU…"].filter(Boolean).join("，")
    return [e.device, (e.phase || "加载模型") + "…"].filter(Boolean).join(" · ")
  }
  if (e.ready && e.backend === "vulkan") {
    return [e.device, e.shared ? "共享内存" : "", e.layers + " / " + e.layerTotal + " 层使用 GPU"]
      .filter(Boolean)
      .join(" · ")
  }
  if (settings.acceleration === "cpu") return "仅使用 CPU 推理，跳过显卡检测。"
  if (e.ready && e.reason) return e.reason + "，已使用 CPU。"
  return "加载模型时优先使用 Vulkan 显卡，不可用时自动切换到 CPU。"
}

export type FileItem = { path: string; type: string; bytes: number }
export type Api = <T = State>(method: string, data?: any) => Promise<T>
export const rpc: Api = async (method, data = {}) => {
  const api = (window as any).pywebview?.api
  if (!api?.rpc) throw new Error("桌面引擎尚未连接。请使用 AgentHarness 客户端启动。")
  const r = await api.rpc(method, data)
  if (!r.ok) throw new Error(r.error || "操作未完成")
  return r.value
}
export function pretty(value: unknown) {
  if (typeof value === "string") {
    try {
      return JSON.stringify(JSON.parse(value), null, 2)
    } catch {
      return value
    }
  }
  return JSON.stringify(value, null, 2)
}
export function short(path: string) {
  return (
    path
      .replace(/[\\/]+$/, "")
      .split(/[\\/]/)
      .pop() || path
  )
}
export const gb = (n: number) => (n / 1073741824).toFixed(1) + " GB"
export const when = (n: number) =>
  new Date(n).toLocaleTimeString("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  })
export const stamp = (n: number) =>
  new Date(n).toDateString() === new Date().toDateString()
    ? when(n)
    : new Date(n).toLocaleDateString("zh-CN", {
        month: "short",
        day: "numeric",
      })
export const messages = (error: unknown) => (error instanceof Error ? error.message : "操作未完成，请重试。")
export const modes: Record<Mode, [string, string]> = {
  chat: ["聊天", "仅用对话内容，不读文件、不联网、不操作电脑"],
  read: ["只读", "可读本机所有文件、搜索网页，不修改文件"],
  write: ["工作区内修改", "可读本机所有文件、搜索网页，仅修改工作区内文件"],
}

export function skillBlock(id: string, mode: Mode, groups: string[]): string {
  if (mode === "chat" && ["desktop", "files", "research", "organize"].includes(id))
    return "需切到只读或工作区内修改"
  if (id === "research" && !groups.includes("web")) return "网页工具已关闭"
  if (id === "desktop" && !groups.includes("desktop")) return "桌面工具已关闭"
  return ""
}
