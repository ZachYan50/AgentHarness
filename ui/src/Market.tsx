import { useEffect, useRef, useState, type CSSProperties } from "react"
import {
  ArrowDownToLine,
  ArrowLeft,
  ArrowUpRight,
  Bookmark,
  Box,
  Check,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  Download,
  FileText,
  Heart,
  Languages,
  LoaderCircle,
  Pause,
  RefreshCw,
  Search,
  Settings2,
  X,
  Info,
  ListFilter,
  BookOpen,
  Trash2,
} from "lucide-react"
import { Landscape } from "./Art"
import { rpc, messages, short, type State } from "./types"
import type { Common } from "./Pages"
import "./market.css"

type Entry = {
  facts?: string[]
  repo: string
  author: string
  name: string
  size: string
  category: string
  about: string
  format: string
  downloads: number
  likes: number
  updated: string
  created: string
  access: boolean
  license: string
  langs: string[]
  tags: string[]
  base: string
  arch: string
  context: number
  parameters: number
  task: string
}
type Variant = {
  id: string
  name: string
  path: string
  bytes: number
  sha: string
  quant: string
  blocked: string
  offset: number
  exists: boolean
}
type Detail = {
  item: Entry
  files: { name: string; bytes: number }[]
  totalFiles: number
  variants: Variant[]
  free: number
  sha: string
  blocked: string
  canFind: boolean
}
type Options = { tasks: [string, string][]; languages: [string, string][]; favorites: Entry[] }
type Transfer = { sha: string; repo: string; name: string; bytes: number; quant: string; offset: number }
type Results = { items: Entry[]; next: string; query: string; task: string; languages: string[] }
type Section = { text: string; index: number; count: number; more: boolean }
type Props = Common & { visible: boolean; library: () => void; settings: () => void }
type Filter = {
  q: string
  language: string
  format: string
  sort: string
  task: string
  size: string
  author: string
  base: string
}
const initial: Filter = {
  q: "",
  task: "",
  format: "",
  language: "",
  size: "",
  sort: "trendingScore",
  author: "",
  base: "",
}
const sortOptions = [
  ["trendingScore", "热度趋势"],
  ["downloads", "下载最多"],
  ["likes", "喜欢最多"],
  ["lastModified", "最近更新"],
  ["createdAt", "最新发布"],
]
const sizes = [
  ["", "参数量"],
  ["max:1B", "1B 以下"],
  ["min:1B,max:5B", "1B – 5B"],
  ["min:5B,max:10B", "5B – 10B"],
  ["min:10B,max:32B", "10B – 32B"],
  ["min:32B,max:70B", "32B – 70B"],
  ["min:70B", "70B 以上"],
]
const formats = [
  ["", "所有格式"],
  ["gguf", "GGUF"],
  ["safetensors", "Safetensors"],
  ["onnx", "ONNX"],
  ["mlx", "MLX"],
  ["pytorch", "PyTorch"],
  ["transformers", "Transformers"],
  ["diffusers", "Diffusers"],
  ["lora", "LoRA"],
]
const suggestions = ["千问", "DeepSeek", "编程", "文生图", "语音转文字", "翻译"]
const palette = ["#147e72", "#6754cb", "#3876bc", "#ad5a25", "#a64c83", "#b04949", "#5d7626", "#147695"]
const fmtCount = (n: number) =>
  n >= 100000000
    ? +(n / 1e8).toFixed(1) + "亿"
    : n >= 10000
      ? +(n / 1e4).toFixed(1) + "万"
      : n.toLocaleString("zh-CN")
function bytes(n: number) {
  if (n >= 1073741824) return +(n / 1073741824).toFixed(2) + " GB"
  if (n >= 1048576) return +(n / 1048576).toFixed(1) + " MB"
  if (n >= 1024) return +(n / 1024).toFixed(1) + " KB"
  return n + " B"
}
function advice(q: string) {
  if (q === "Q4_K_M") return "均衡推荐，兼顾质量和内存占用，第一次用可以选它。"
  if (/Q[123]/.test(q)) return "占用较小，回答质量可能下降。"
  if (/Q4/.test(q)) return "偏重节省空间，适合日常对话。"
  if (/Q[56]/.test(q)) return "保留更多细节，内存占用高于常见的四位量化。"
  if (/Q8|F16|F32/.test(q)) return "精度较高，文件和内存占用也较大。"
  return "请对照作者说明，确认量化方式和引擎支持。"
}
function Emblem({ item }: { item: Entry }) {
  const n = [...item.author].reduce((a, c) => (Math.imul(a, 31) + c.charCodeAt(0)) >>> 0, 0)
  const color = palette[n % palette.length]
  return (
    <span aria-hidden className="shop-emblem" style={{ "--tile": color } as CSSProperties}>
      {item.author[0].toUpperCase()}
    </span>
  )
}
function Stats({ item }: { item: Entry }) {
  return (
    <div className="shop-stats">
      <span title={"近 30 天下载量 · " + item.downloads.toLocaleString()}>
        <ArrowDownToLine />
        {fmtCount(item.downloads)}
      </span>
      <span title={"Hugging Face 喜欢数 · " + item.likes.toLocaleString()}>
        <Heart />
        {fmtCount(item.likes)}
      </span>
    </div>
  )
}
function Save({ saved, act }: { saved: boolean; act: () => void }) {
  const title = saved ? "取消收藏" : "收藏模型"
  return (
    <button
      type="button"
      className={"icon shop-save" + (saved ? " saved" : "")}
      onClick={act}
      aria-label={title}
      title={title}
      aria-pressed={saved}
    >
      <Bookmark fill={saved ? "currentColor" : "none"} />
    </button>
  )
}
function Product({
  item,
  open,
  saved,
  save,
}: {
  item: Entry
  open: () => void
  saved: boolean
  save: () => void
}) {
  return (
    <article className="shop-item">
      <div className="shop-row">
        <Emblem item={item} />
        <div className="grow">
          <button className="shop-name" title={item.repo} onClick={open}>
            {item.name}
          </button>
          <div className="shop-author truncate">{item.author}</div>
        </div>
        <Save saved={saved} act={save} />
      </div>
      <div className="shop-tags">
        <span className="shop-category">{item.category}</span>
        {item.size && <span>{item.size}</span>}
        {item.format && <span>{item.format}</span>}
        {item.access && <span>需授权</span>}
      </div>
      <p>{item.about}</p>
      <div className="shop-row shop-bottom">
        <Stats item={item} />
        <span className="shop-link">
          {item.format === "GGUF" && !item.access ? "查看版本" : "查看详情"}
          <ChevronRight />
        </span>
      </div>
    </article>
  )
}

function Readme({ info, common }: { info: Detail; common: Common }) {
  const [issue, setIssue] = useState("")
  const { state, busy, change } = common
  const [part, setPart] = useState<Section>()
  const [error, setError] = useState("")
  const [translated, setTranslated] = useState<{ text: string; truncated: boolean }>()
  const [index, setIndex] = useState(0)
  const [retry, setRetry] = useState(0)
  const req = { repo: info.item.repo, sha: info.sha, index }
  useEffect(() => {
    let stopped = false
    setError("")
    setIssue("")
    setPart(undefined)
    setTranslated(undefined)
    rpc<Section>("shopCard", req)
      .then((x) => {
        if (!stopped) setPart(x)
      })
      .catch((e) => {
        if (!stopped) setError(messages(e))
      })
    return () => {
      stopped = true
    }
  }, [index, retry, info.sha])
  const translating = busy === "shopTranslate"
  const current = state.models.find((m) => m.id === state.selected)
  if (error)
    return (
      <div className="shop-info">
        <p>{error}</p>
        <button className="tiny" onClick={() => setRetry((x) => x + 1)}>
          重试
        </button>
      </div>
    )
  if (!part) return <Loading label="正在读取作者说明…" />
  return (
    <div className="shop-readme">
      <div className="shop-row">
        <b className="grow">
          说明正文 · {index + 1} / {part.count}
        </b>
        <button
          className="icon"
          disabled={index === 0 || translating}
          onClick={() => setIndex(index - 1)}
          aria-label="上一段"
        >
          <ChevronLeft />
        </button>
        <button
          className="icon"
          disabled={index + 1 === part.count || translating}
          onClick={() => setIndex(index + 1)}
          aria-label="下一段"
        >
          <ChevronRight />
        </button>
      </div>
      <div className="shop-info">
        <div className="shop-row">
          <div className="grow">
            <b>本地中文翻译</b>
            <p>
              {current ? "由 " + current.name + " 翻译，仅供参考。" : "导入中文对话模型后，可离线翻译原文。"}
            </p>
          </div>
          {translating ? (
            <button className="btn" onClick={() => change("stop")}>
              停止翻译
            </button>
          ) : (
            !translated && (
              <button
                className="btn"
                disabled={!current || !!busy || !!state.live}
                onClick={async () => {
                  setIssue("")
                  const val = await change("shopTranslate", req, undefined, setIssue)
                  if (val) setTranslated(val)
                }}
              >
                <Languages />
                翻译本段
              </button>
            )
          )}
        </div>
        {translating && <Loading label="正在用本地模型翻译…" />}
        {issue && (
          <p className="caution" role="alert">
            {issue}
          </p>
        )}
        {translated && (
          <p className="preserve shop-translated">
            {translated.text}
            {translated.truncated ? "\n（本段译文已截断）" : ""}
          </p>
        )}
      </div>
      <p className="preserve">{part.text}</p>
      <small>原文已省略图片、代码和部分格式。{part.more ? "内容较长，完整说明见原站。" : ""}</small>
    </div>
  )
}
function Loading({ label }: { label: string }) {
  return (
    <div className="shop-loading" role="status">
      <LoaderCircle className="spinner" />
      {label}
    </div>
  )
}

function Files({ info, select }: { info: Detail; select: (id: string) => void }) {
  const [query, write] = useState("")
  const [limit, more] = useState(60)
  const shown = info.files.filter((f) => f.name.toLowerCase().includes(query.trim().toLowerCase()))
  return (
    <div className="shop-files">
      <input
        value={query}
        onChange={(e) => {
          write(e.target.value)
          more(60)
        }}
        placeholder="在仓库文件中搜索"
        aria-label="在仓库文件中搜索"
      />
      {shown.slice(0, limit).map((f) => {
        const v = info.variants.find((v) => v.path === f.name)
        return (
          <div className="shop-row" key={f.name}>
            <FileText />
            <span className="grow">{f.name}</span>
            <small>{bytes(f.bytes)}</small>
            {v && (
              <button className="tiny" disabled={!!v.blocked} onClick={() => select(v.id)}>
                选择
              </button>
            )}
          </div>
        )
      })}
      {!shown.length && <p>没有匹配的文件。</p>}
      {shown.length > limit && (
        <button className="btn" onClick={() => more((n) => n + 60)}>
          更多文件
        </button>
      )}
      {info.totalFiles > info.files.length && <p>仓库文件较多，其余文件可在原站查看。</p>}
    </div>
  )
}
function Progress({ transfer, pause }: { transfer: NonNullable<State["transfer"]>; pause: () => void }) {
  const percent = Math.min(100, (100 * transfer.current) / transfer.total)
  const seconds = transfer.rate ? Math.ceil((transfer.total - transfer.current) / transfer.rate) : 0
  const remaining =
    seconds < 60
      ? seconds + " 秒"
      : seconds < 3600
        ? Math.ceil(seconds / 60) + " 分钟"
        : (seconds / 3600).toFixed(1) + " 小时"
  return (
    <div className="shop-progress">
      <div className="shop-row">
        <strong className="grow">
          {transfer.stage} · {percent.toFixed(1)}%
        </strong>
        <small>
          {bytes(transfer.current)} / {bytes(transfer.total)}
        </small>
        <button className="btn" onClick={pause}>
          <Pause />
          暂停
        </button>
      </div>
      <progress value={transfer.current} max={transfer.total} aria-label={transfer.stage + "进度"} />
      {!!transfer.rate && seconds > 0 && (
        <small>
          {bytes(transfer.rate)}/秒 · 预计还需 {remaining}
        </small>
      )}
    </div>
  )
}

type DetailProps = {
  resume?: string
  linkedFile?: string
  repo: string
  common: Props
  close: () => void
  save: (entry: Entry) => void
  favorite: (id: string) => boolean
  navigate: (filters: Filter) => void
  go: (repo: string) => void
}
function ProductDetail({
  repo,
  common,
  close,
  save,
  favorite,
  navigate,
  go,
  resume,
  linkedFile,
}: DetailProps) {
  const [summary, setSummary] = useState("")
  const [issue, setIssue] = useState("")
  const { state: s, change, busy, library, settings } = common
  const [tab, setTab] = useState(0)
  const [info, setInfo] = useState<Detail>()
  const [error, setError] = useState("")
  const [retry, setRetry] = useState(0)
  const [choice, choose] = useState("")
  const scroll = useRef<HTMLDivElement>(null)
  const manual = useRef("")
  const ref = useRef<HTMLDialogElement>(null)
  const locked = busy === "download" || busy === "shopTranslate"
  const variant = info?.variants.find((v) => v.id === choice)
  const existing =
    variant &&
    s.models.find(
      (m) => short(m.path).toLowerCase() === variant.name.toLowerCase() && m.bytes === variant.bytes,
    )
  const selected = existing && existing.id === s.selected
  const available = variant && info && info.free >= variant.bytes - variant.offset + 100000000
  const item = info?.item
  const paused = !!variant?.offset
  const find = () => item && navigate({ ...initial, base: item.repo, format: "gguf", sort: "downloads" })
  const warning =
    info?.blocked ||
    variant?.blocked ||
    (variant?.exists && !existing
      ? "模型目录中已有同名文件，请先在本地模型中核对。"
      : variant && !existing && !available
        ? "模型目录空间不足，请清理后重试。"
        : "")
  useEffect(() => {
    const el = ref.current
    if (el && !el.open) el.showModal()
    return () => {
      el?.close()
    }
  }, [])
  useEffect(() => {
    let disposed = false
    setError("")
    rpc<Detail>("shopDetail", { repo })
      .then((value) => {
        if (disposed) return
        setInfo(value)
        const prior = resume && value.variants.find((f) => f.sha === resume)
        const linked = linkedFile && value.variants.find((f) => f.path === linkedFile)
        if (linkedFile && !manual.current) {
          setIssue(
            linked
              ? "已选中链接里的文件，下载使用仓库当前版本。"
              : "当前仓库未提供链接中的可导入文件，请核对版本并重新选择。",
          )
        }
        if (resume && !prior) setIssue("作者已更新此文件，旧版无法续传。请核对新版本后再下载。")
        const v =
          value.variants.find((f) => f.id === manual.current) ||
          linked ||
          prior ||
          value.variants.find((f) => f.offset > 0 && !f.blocked) ||
          value.variants[0]
        choose(v?.id || "")
      })
      .catch((err) => {
        if (!disposed) setError(messages(err))
      })
    return () => {
      disposed = true
    }
  }, [repo, retry, s.settings.modelLimit])
  useEffect(() => {
    scroll.current?.scrollTo(0, 0)
  }, [tab])
  function pick(id: string) {
    manual.current = id
    choose(id)
    setTab(0)
    setIssue("")
  }
  async function install() {
    if (!variant || !!busy || !!s.live) return
    if (existing) {
      if (selected || (await change("select", { id: existing.id }, "已切换本地模型"))) library()
      return
    }
    manual.current = variant.id
    setIssue("")
    const ok = await change("download", { id: variant.id }, "已校验并导入，已选为当前模型", setIssue)
    if (ok) {
      library()
      return
    }
    setRetry((x) => x + 1)
  }
  function source() {
    void rpc("shopSource", { repo: item?.repo || repo }).catch((e) => setIssue(messages(e)))
  }
  return (
    <dialog
      className="shop-dialog"
      ref={ref}
      aria-label="模型详情"
      onCancel={(e) => {
        e.preventDefault()
        if (!locked) close()
      }}
      onClick={(e) => {
        if (!locked && e.target === e.currentTarget) close()
      }}
    >
      <div className="shop-sheet">
        <div className="shop-row shop-sheet-bar">
          <button className="tiny" disabled={locked} onClick={close}>
            <ArrowLeft />
            返回商店
          </button>
          <span className="grow" />
          <button className="tiny" onClick={source}>
            原站
            <ArrowUpRight />
          </button>
          {item && <Save saved={favorite(item.repo)} act={() => save(item)} />}
          <button className="icon" aria-label="关闭详情" disabled={locked} onClick={close}>
            <X />
          </button>
        </div>
        {error ? (
          <div className="shop-empty">
            <CircleAlert />
            <b>{error}</b>
            <button className="btn" onClick={() => setRetry((x) => x + 1)}>
              重新加载
            </button>
          </div>
        ) : !info || !item ? (
          <Loading label={"正在读取 " + repo + "…"} />
        ) : (
          <>
            <div className="shop-sheet-head">
              <div className="shop-row">
                <Emblem item={item} />
                <div className="grow">
                  <h2>{item.name}</h2>
                  <button
                    className="shop-link"
                    disabled={locked}
                    onClick={() => navigate({ ...initial, author: item.author })}
                  >
                    {item.author}
                    <ChevronRight />
                  </button>
                </div>
                <Stats item={item} />
              </div>
              <div className="shop-tabs">
                {["中文简介", "作者说明", "文件 · " + info.totalFiles].map((t, i) => (
                  <button
                    key={t}
                    className={tab === i ? "on" : ""}
                    aria-pressed={tab === i}
                    disabled={locked}
                    onClick={() => setTab(i)}
                  >
                    {t}
                  </button>
                ))}
              </div>
            </div>
            <div className="shop-sheet-body" ref={scroll} key={tab}>
              {tab === 1 ? (
                <Readme info={info} common={common} />
              ) : tab === 2 ? (
                <Files info={info} select={pick} />
              ) : (
                <>
                  <div className="shop-row shop-desc-line">
                    <b>{item.category}</b>
                    <small className="grow">根据仓库信息整理</small>
                    {s.selected &&
                      info.sha &&
                      !summary &&
                      (busy === "shopTranslate" ? (
                        <button className="shop-link" onClick={() => change("stop")}>
                          <LoaderCircle className="spinner" />
                          正在提炼 · 停止
                        </button>
                      ) : (
                        <button
                          className="shop-link"
                          disabled={!!busy || !!s.live}
                          title="用当前本地模型总结作者说明开头"
                          onClick={async () => {
                            setIssue("")
                            const val = await change(
                              "shopTranslate",
                              { repo: item.repo, sha: info.sha, summary: true },
                              undefined,
                              setIssue,
                            )
                            if (val) setSummary(val.text + (val.truncated ? "…" : ""))
                          }}
                        >
                          <Languages />
                          提炼作者说明
                        </button>
                      ))}
                  </div>
                  <p className="shop-description">{item.about}</p>
                  {summary && (
                    <div className="shop-info">
                      <strong>中文提要</strong>
                      <p className="preserve shop-translated">{summary}</p>
                      <small>本地模型根据说明开头生成，请与原文核对。</small>
                    </div>
                  )}
                  {!!item.facts?.length && (
                    <div className="shop-tags">
                      {item.facts
                        .filter(
                          (t) =>
                            !item.about.includes(t) &&
                            !t.startsWith("基于 ") &&
                            !t.startsWith("标注语言") &&
                            !t.startsWith("标称上下文"),
                        )
                        .map((t) => (
                          <span key={t}>{t}</span>
                        ))}
                    </div>
                  )}
                  <div className="shop-facts">
                    {[
                      ["参数量", item.size || "未标注"],
                      ["格式 / 框架", item.format || "未标注"],
                      ["许可协议", item.license || "未标注"],
                      ["更新时间", item.updated || "未标注"],
                      ["模型架构", item.arch || "未标注"],
                      ["上下文", item.context ? item.context.toLocaleString() + " 词元" : "未标注"],
                    ].map(([key, value]) => (
                      <div key={key}>
                        <small>{key}</small>
                        <b>{value}</b>
                      </div>
                    ))}
                  </div>
                  {variant && (
                    <div className="shop-choice">
                      <div className="shop-row">
                        <b className="grow">选择下载版本</b>
                        <small>剩余空间 {bytes(info.free)}</small>
                      </div>
                      <select
                        value={variant.id}
                        aria-label="下载版本"
                        disabled={locked}
                        onChange={(e) => pick(e.target.value)}
                      >
                        {info.variants.map((f, i) => (
                          <option key={f.id} value={f.id}>
                            {f.quant}
                            {!i && f.quant === "Q4_K_M" ? " · 推荐" : ""}　{bytes(f.bytes)}
                            {f.offset ? " · 可续传" : f.exists ? " · 已存在" : ""}　{f.name}
                          </option>
                        ))}
                      </select>
                      <p>{advice(variant.quant)}</p>
                      <details>
                        <summary>文件位置与校验信息</summary>
                        <p>仓库文件　{variant.path}</p>
                        <p>保存目录　{s.folder}</p>
                        <p>SHA-256　{variant.sha}</p>
                      </details>
                    </div>
                  )}
                  {item.langs.length > 0 && <p>标注语言　{item.langs.join("、")}</p>}
                  {item.base && (
                    <p>
                      基础模型　
                      <button className="shop-link" disabled={locked} onClick={() => go(item.base)}>
                        {item.base}
                        <ChevronRight />
                      </button>
                    </p>
                  )}
                  {item.tags.length > 0 && (
                    <details className="shop-raw">
                      <summary>原始标签与版本</summary>
                      <div className="shop-tags">
                        {item.tags.map((t) => (
                          <span key={t}>{t}</span>
                        ))}
                      </div>
                      <p>
                        发布于 {item.created || "未知日期"} · 版本 {info.sha.slice(0, 10)}
                      </p>
                    </details>
                  )}
                  <button className="tiny shop-read-link" disabled={locked} onClick={() => setTab(1)}>
                    <Languages />
                    阅读并翻译作者说明
                    <ChevronRight />
                  </button>
                </>
              )}
            </div>
            <div className="shop-sheet-footer">
              {!!issue && (
                <p className="shop-issue" role="alert">
                  {issue}
                </p>
              )}
              {s.transfer ? (
                <Progress transfer={s.transfer} pause={() => change("stop")} />
              ) : busy === "download" ? (
                <Loading label="正在准备下载…" />
              ) : (
                <>
                  {warning && (
                    <div className="shop-warning">
                      <Info />
                      <p>{warning}</p>
                    </div>
                  )}
                  <div className="shop-row">
                    {variant && !warning ? (
                      <>
                        <div className="grow">
                          <b>
                            {variant.quant} · {bytes(variant.bytes)}
                          </b>
                          <p>
                            {existing
                              ? selected
                                ? "当前模型"
                                : "已导入同名、同大小的文件"
                              : paused
                                ? "已下载 " + bytes(variant.offset) + "，继续时校验完整文件。"
                                : "校验后自动选用，不会删除已有模型。"}
                          </p>
                        </div>
                        <button className="btn primary" disabled={!!busy || !!s.live} onClick={install}>
                          {existing ? <Check /> : <Download />}
                          {existing
                            ? selected
                              ? "查看本地模型"
                              : "使用本地模型"
                            : paused
                              ? "继续下载并导入"
                              : "下载并导入"}
                        </button>
                      </>
                    ) : (
                      <>
                        <span className="grow" />
                        {warning.includes("上限") && (
                          <button className="btn" disabled={locked} onClick={settings}>
                            <Settings2 />
                            推理参数
                          </button>
                        )}
                        {info.canFind ? (
                          <button className="btn primary" disabled={locked} onClick={find}>
                            <Search />
                            查找 GGUF 版本
                          </button>
                        ) : (
                          <button className="btn" disabled={locked} onClick={close}>
                            返回列表
                          </button>
                        )}
                      </>
                    )}
                  </div>
                  {!!s.live && <p>请等待当前任务结束后再切换模型。</p>}
                </>
              )}
            </div>
          </>
        )}
      </div>
    </dialog>
  )
}

function Picker({
  value,
  values,
  label,
  choose,
  icon = false,
}: {
  value: string
  values: string[][]
  label: string
  choose: (v: string) => void
  icon?: boolean
}) {
  return (
    <label className={"shop-picker" + (value && !icon ? " filtered" : "") + (icon ? " sort" : "")}>
      {icon && <ListFilter />}
      <select aria-label={label} value={value} onChange={(e) => choose(e.target.value)}>
        {values.map(([v, t]) => (
          <option key={v} value={v}>
            {t}
          </option>
        ))}
      </select>
    </label>
  )
}

export function Market(common: Props) {
  const [guide, setGuide] = useState(false)
  const [resume, resumeFrom] = useState("")
  const [transfers, setTransfers] = useState<Transfer[]>([])
  const { visible, notify, library, busy } = common
  const [loaded, setLoaded] = useState(false)
  const [filters, setFilters] = useState(initial)
  const [query, type] = useState("")
  const [options, setOptions] = useState<Options>({ tasks: [], languages: [], favorites: [] })
  const [data, setData] = useState<Results>()
  const [pending, wait] = useState<"list" | "next" | "">("")
  const [failure, fail] = useState("")
  const [saved, setSaved] = useState(false)
  const [{ repo, linkedFile }, openDetail] = useState({ repo: "", linkedFile: "" })
  function show(repo: string, linkedFile = "") {
    openDetail({ repo, linkedFile })
  }
  const scroll = useRef<HTMLDivElement>(null)
  const serial = useRef(0)
  const pinning = useRef(false)
  useEffect(() => {
    if (visible && !busy && !common.state.live) {
      rpc<Transfer[]>("shopTransfers")
        .then(setTransfers)
        .catch(() => {})
    }
  }, [visible, busy, !!common.state.live])
  function discard(item: Transfer) {
    common.confirm(
      "清除未完成的下载？",
      item.name + "\n将删除 " + bytes(item.offset) + " 临时文件。重新下载会从头开始。",
      async () => {
        try {
          setTransfers(await rpc<Transfer[]>("shopDiscard", { confirmed: true, sha: item.sha }))
          notify("已清除临时文件")
        } catch (e) {
          notify(messages(e))
        }
      },
      "清除",
    )
  }
  const [stamp, setStamp] = useState(0)
  const favorite = (id: string) => options.favorites.some((x) => x.repo === id)
  const changed = Object.keys(initial).some((k) => filters[k as keyof Filter] !== initial[k as keyof Filter])
  const entries = saved
    ? options.favorites.filter((item) =>
        [item.repo, item.category, item.about, item.format, item.size, ...item.langs]
          .join(" ")
          .toLowerCase()
          .includes(query.trim().toLowerCase()),
      )
    : data?.items || []
  useEffect(() => {
    if (visible && !loaded) {
      setLoaded(true)
      rpc<Options>("shopOptions")
        .then(setOptions)
        .catch((e) => notify(messages(e)))
      void load(initial)
    }
    if (!visible && !busy) {
      show("")
      resumeFrom("")
    }
  }, [visible])

  async function load(next: Filter, token = "", refresh = false) {
    const request = ++serial.current
    fail("")
    wait(token ? "next" : "list")
    if (!token) {
      setFilters(next)
      setData(undefined)
      scroll.current?.scrollTo(0, 0)
    }
    try {
      const response = await rpc<Results>("shopList", token ? { next: token } : { ...next, refresh })
      if (serial.current !== request) return
      setData((previous) => {
        if (!previous || !token) return response
        const seen = new Set(previous.items.map((x) => x.repo))
        return { ...response, items: [...previous.items, ...response.items.filter((x) => !seen.has(x.repo))] }
      })
      setStamp(Date.now())
    } catch (e) {
      if (serial.current === request) fail(messages(e))
    } finally {
      if (serial.current === request) wait("")
    }
  }
  function navigate(next: Filter) {
    show("")
    setSaved(false)
    resumeFrom("")
    setGuide(false)
    type(next.q)
    void load(next)
  }
  function submit() {
    // Filtering bookmarks is always local, including Enter in the search field.
    if (saved) return
    const q = query.trim()
    if (/^https:\/\/huggingface\.co\//i.test(q) || /^[\w.-]+\/[\w.-]+$/.test(q)) {
      const path = q
        .replace(/^https:\/\/huggingface\.co\//i, "")
        .split(/[?#]/)[0]
        .replace(/\/+$/, "")
      if (!path) return navigate(initial)
      const parts = path.split("/")
      const file = /^(blob|resolve)$/i.test(parts[2]) && /\.gguf$/i.test(path) ? parts.slice(4).join("/") : ""
      try {
        show(parts.slice(0, 2).join("/"), decodeURIComponent(file))
      } catch {
        notify("链接里的文件名不完整，请重新复制模型链接。")
      }
      return
    }
    navigate({ ...filters, q, base: "", author: "" })
  }
  function filter(key: keyof Filter, value: string) {
    navigate({ ...filters, [key]: value, base: key === "format" ? "" : filters.base })
  }
  function tab(bookmarks: boolean) {
    if (saved === bookmarks) return
    setSaved(bookmarks)
    setGuide(false)
    type(bookmarks ? "" : filters.q)
    scroll.current?.scrollTo(0, 0)
  }
  async function save(item: Entry) {
    if (pinning.current) return
    pinning.current = true
    try {
      const result = await rpc<Entry[]>("shopFavorite", { repo: item.repo, save: !favorite(item.repo) })
      setOptions((o) => ({ ...o, favorites: result }))
    } catch (e) {
      notify(messages(e))
    } finally {
      pinning.current = false
    }
  }
  if (!loaded && !visible) return null
  const translated =
    data &&
    [data.query, options.tasks.find((x) => x[0] === data.task)?.[1], ...data.languages]
      .filter(Boolean)
      .join(" · ")
  return (
    <div className="scroll-page shop-scroll" ref={scroll} hidden={!visible}>
      <div className="shop">
        <div className="shop-hero">
          {visible && <Landscape />}
          <div className="shop-row shop-heading">
            <h1>模型商店</h1>
            <span className="shop-hf">
              <span aria-hidden>🤗</span> Hugging Face
            </span>
            <span className="grow" />
            <button className="btn" onClick={library}>
              <Box />
              本地模型
            </button>
          </div>
          <form
            className="shop-search"
            onSubmit={(e) => {
              e.preventDefault()
              submit()
            }}
          >
            <Search />
            <input
              value={query}
              onChange={(e) => type(e.target.value)}
              aria-label="搜索模型"
              maxLength={260}
              placeholder={
                saved ? "在我的收藏中搜索" : "搜索模型、输入中文用途，或粘贴 Hugging Face 模型链接"
              }
            />
            {query && (
              <button
                type="button"
                className="icon"
                aria-label="清空搜索"
                onClick={() => {
                  type("")
                  if (!saved) navigate({ ...filters, q: "", author: "", base: "" })
                }}
              >
                <X />
              </button>
            )}
            {!saved && (
              <button type="submit" className="btn primary">
                搜索
              </button>
            )}
          </form>
          {!saved && (
            <div className="shop-samples">
              <small>试试</small>
              {suggestions.map((q) => (
                <button key={q} onClick={() => navigate({ ...initial, q, sort: "downloads" })}>
                  {q}
                </button>
              ))}
              <span className="grow" />
              <button className="shop-guide-link" aria-expanded={guide} onClick={() => setGuide(!guide)}>
                <BookOpen />
                怎么选模型？
              </button>
            </div>
          )}
        </div>
        {guide && (
          <div className="shop-guide">
            <div className="shop-row">
              <strong className="grow">第一次下载，从这里开始</strong>
              <button className="icon" aria-label="关闭指南" onClick={() => setGuide(false)}>
                <X />
              </button>
            </div>
            <p>
              用来聊天或做任务，优先选名称带 Instruct（指令）或 Chat（对话）的模型。选择 GGUF
              格式，再点「下载并导入」，下载完成后会自动选用。
            </p>
            <div className="shop-examples">
              {[
                ["日常对话", "千问 2.5 · 1.5B", "Qwen/Qwen2.5-1.5B-Instruct-GGUF"],
                ["中文写作", "千问 3 · 4B", "unsloth/Qwen3-4B-Instruct-2507-GGUF"],
                ["读写代码", "千问 Coder · 1.5B", "Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF"],
                ["逻辑推理", "DeepSeek R1 · 1.5B", "unsloth/DeepSeek-R1-Distill-Qwen-1.5B-GGUF"],
              ].map(([name, label, id]) => (
                <button key={id} onClick={() => show(id)}>
                  <div className="grow">
                    <b>{name}</b>
                    <small>{label}</small>
                  </div>
                  <ChevronRight />
                </button>
              ))}
            </div>
            <p>
              <b>B</b> 表示十亿个参数，<b>GB</b> 是文件大小。相同模型有多个版本时，<b>Q4_K_M</b>{" "}
              通常兼顾质量和占用。原版没有 GGUF 时，可在详情页查找对应量化版。
            </p>
          </div>
        )}
        {!saved && transfers.length > 0 && (
          <div className="shop-resume">
            <strong>未完成的下载</strong>
            {transfers.map((item) => (
              <div key={item.sha} className="shop-row">
                <div className="grow">
                  <p className="truncate" title={item.repo}>
                    {item.name}
                  </p>
                  <small>
                    已下载 {bytes(item.offset)} / {bytes(item.bytes)}
                  </small>
                </div>
                <button
                  className="btn"
                  onClick={() => {
                    resumeFrom(item.sha)
                    show(item.repo)
                  }}
                >
                  查看并继续
                </button>
                <button
                  className="icon"
                  disabled={!!busy || !!common.state.live}
                  title="清除临时文件"
                  aria-label="清除临时文件"
                  onClick={() => discard(item)}
                >
                  <Trash2 />
                </button>
              </div>
            ))}
          </div>
        )}
        <div className="shop-row shop-nav">
          <div className="shop-tabs grow">
            <button className={!saved ? "on" : ""} aria-pressed={!saved} onClick={() => tab(false)}>
              全站模型
            </button>
            <button className={saved ? "on" : ""} aria-pressed={saved} onClick={() => tab(true)}>
              我的收藏{options.favorites.length > 0 && <small>{options.favorites.length}</small>}
            </button>
          </div>
          {!saved && (
            <>
              <Picker
                value={filters.sort}
                values={filters.q ? [["trendingScore", "综合排序"], ...sortOptions.slice(1)] : sortOptions}
                label="排序方式"
                icon
                choose={(v) => filter("sort", v)}
              />
              <button
                className="icon"
                title="刷新目录"
                aria-label="刷新目录"
                disabled={!!pending}
                onClick={() => load(filters, "", true)}
              >
                <RefreshCw />
              </button>
            </>
          )}
        </div>
        {!saved && (
          <div className="shop-row shop-filters">
            <Picker
              value={filters.task}
              label="任务类型"
              values={[["", "所有用途"], ...options.tasks]}
              choose={(v) => filter("task", v)}
            />
            <Picker
              value={filters.language}
              label="语言"
              values={[["", "所有语言"], ...options.languages]}
              choose={(v) => filter("language", v)}
            />
            <Picker
              value={filters.format}
              label="模型格式"
              values={formats}
              choose={(v) => filter("format", v)}
            />
            <Picker value={filters.size} label="参数量" values={sizes} choose={(v) => filter("size", v)} />
            {changed && (
              <button className="tiny" onClick={() => navigate(initial)}>
                重置
              </button>
            )}
            <span className="grow" />
            {filters.format !== "gguf" && (
              <button className="shop-link" onClick={() => filter("format", "gguf")}>
                <Download />
                只看 GGUF
              </button>
            )}
          </div>
        )}
        {!saved &&
          (filters.base || filters.author || (!!filters.q && translated && translated !== filters.q)) && (
            <div className="shop-hint">
              {filters.base
                ? "基础模型 · " + filters.base
                : filters.author
                  ? "发布者 · " + filters.author
                  : "检索词 · " + translated}
              {filters.base && (
                <button
                  className="shop-link"
                  onClick={() =>
                    navigate({ ...initial, format: "gguf", q: short(filters.base), sort: "downloads" })
                  }
                >
                  按名称扩大搜索
                  <ChevronRight />
                </button>
              )}
            </div>
          )}
        {!saved && pending === "list" && (
          <>
            <Loading label="正在读取 Hugging Face 模型目录…" />
            <div className="shop-grid" aria-hidden>
              {[1, 2, 3, 4, 5, 6].map((i) => (
                <div key={i} className="shop-skeleton" />
              ))}
            </div>
          </>
        )}
        {!!entries.length && (
          <div className="shop-grid">
            {entries.map((item) => (
              <Product
                key={item.repo}
                item={item}
                saved={favorite(item.repo)}
                open={() => show(item.repo)}
                save={() => save(item)}
              />
            ))}
          </div>
        )}
        {!saved && !!failure ? (
          <div className="shop-empty">
            <CircleAlert />
            <b>{failure}</b>
            <button className="btn" onClick={() => load(filters, data?.next || "", true)}>
              重试
            </button>
          </div>
        ) : (
          <>
            {(saved || (!pending && !data?.next)) && !entries.length && (
              <div className="shop-empty">
                {saved ? <Bookmark /> : <Search />}
                <b>
                  {saved && !options.favorites.length
                    ? "还没有收藏模型"
                    : filters.base
                      ? "未找到标注了来源的量化版本"
                      : "没有找到匹配的模型"}
                </b>
                <p>
                  {saved
                    ? "点模型卡片右上角的书签，收藏保存在本机。"
                    : "试试更短的模型名称，或清除筛选条件。"}
                </p>
                {saved ? (
                  <button className="btn" onClick={() => tab(false)}>
                    浏览全站
                  </button>
                ) : filters.base ? (
                  <button
                    className="btn"
                    onClick={() =>
                      navigate({ ...initial, q: short(filters.base), format: "gguf", sort: "downloads" })
                    }
                  >
                    按名称查找 GGUF
                  </button>
                ) : (
                  <button className="btn" onClick={() => navigate(initial)}>
                    重置筛选
                  </button>
                )}
              </div>
            )}
            {!saved && data && (
              <div className="shop-more">
                {data.next && (
                  <button className="btn" disabled={!!pending} onClick={() => load(filters, data.next)}>
                    {pending ? "加载中…" : "加载更多模型"}
                  </button>
                )}
                <small>
                  已显示 {entries.length} 个模型 ·{" "}
                  {new Date(stamp).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" })} 获取
                  {!data.next ? " · 已到底" : ""}
                </small>
              </div>
            )}
          </>
        )}
        <p className="shop-note">
          <Info />
          浏览和下载连接 Hugging Face。当前支持导入单文件 GGUF 对话模型。
        </p>
      </div>
      {!!repo && visible && (
        <ProductDetail
          key={repo}
          repo={repo}
          common={common}
          resume={resume}
          linkedFile={linkedFile}
          close={() => {
            show("")
            resumeFrom("")
          }}
          favorite={favorite}
          save={save}
          navigate={navigate}
          go={(r) => {
            resumeFrom("")
            show(r)
          }}
        />
      )}
    </div>
  )
}
