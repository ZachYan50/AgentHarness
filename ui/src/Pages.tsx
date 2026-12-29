import { Fragment, useState, type ReactNode } from "react"
import {
  Activity,
  ArrowUpRight,
  Box,
  Check,
  ChevronRight,
  CircleAlert,
  CircleCheck,
  Cpu,
  Download,
  Ellipsis,
  FolderOpen,
  Globe2,
  ImagePlus,
  Info,
  Layers,
  MemoryStick,
  Monitor,
  Moon,
  Play,
  Plug,
  Plus,
  Power,
  RefreshCw,
  ShieldCheck,
  SquareTerminal,
  Sun,
  Trash2,
  X,
} from "lucide-react"
import { ActionRow, Modal, Pop, Rich, SkillIcon, Switch } from "./components"
import {
  modes,
  engineDetail,
  skillBlock,
  gb,
  short,
  type State,
  type Model,
  type Skill,
  type Prefs,
  type Server,
  pretty,
  rpc,
  messages,
} from "./types"

export type Common = {
  state: State
  change: (method: string, data?: any, success?: string, failure?: (error: string) => void) => Promise<any>
  busy: string
  notify: (s: string) => void
  confirm: (title: string, body: string, ok: () => void, label?: string) => void
}

export function Bar({
  title,
  description,
  action,
}: {
  title: string
  description: string
  action?: ReactNode
}) {
  return (
    <div className="page-title">
      <div className="grow">
        <h1>{title}</h1>
        <p>{description}</p>
      </div>
      {action}
    </div>
  )
}
export function Row({
  name,
  note,
  children,
  icon,
}: {
  name: string
  note?: string
  children?: ReactNode
  icon?: ReactNode
}) {
  return (
    <div className="setting-row">
      {icon}
      <div className="grow">
        <b>{name}</b>
        {note && <p>{note}</p>}
      </div>
      {children}
    </div>
  )
}

function DeleteModel({
  model,
  close,
  change,
  busy,
}: {
  model: Model
  close: () => void
  change: Common["change"]
  busy: string
}) {
  const [includeLink, setIncludeLink] = useState(false)
  const remaining = model.links - (includeLink ? 2 : 1)
  return (
    <Modal title="删除模型？" close={close}>
      <div className="delete-model">
        <strong>
          {model.name} · {gb(model.bytes)}
        </strong>
        <p>{model.path}</p>
        {model.projectLink && (
          <label>
            <input type="checkbox" checked={includeLink} onChange={(e) => setIncludeLink(e.target.checked)} />
            同时删除项目目录中的硬链接
            <p>{model.projectLink}</p>
          </label>
        )}
      </div>
      <p>
        {remaining > 0
          ? "还有 " + remaining + " 个路径指向同一份数据，本次删除不会释放磁盘空间。"
          : "预计释放 " + gb(model.bytes) + " 磁盘空间。"}
        {model.mm && "配套的视觉投影文件将保留。"}
      </p>
      <p className="caution">
        {model.external ? "这会删除你导入的原始文件" : "选定的文件将永久删除"}，不经过回收站。
      </p>
      <div className="actions end">
        <button className="btn" autoFocus onClick={close}>
          取消
        </button>
        <button
          className="btn warn"
          disabled={!!busy}
          onClick={() => {
            close()
            void change(
              "deleteModel",
              {
                id: model.id,
                revision: model.revision,
                confirmed: true,
                projectLink: includeLink ? model.projectLink : null,
              },
              "模型文件已删除",
            )
          }}
        >
          <Trash2 />
          永久删除
        </button>
      </div>
    </Modal>
  )
}

function DeviceSelect({ state: s, change, busy }: Pick<Common, "state" | "change" | "busy">) {
  return (
    <select
      aria-label="推理设备"
      disabled={!!busy || !!s.live || s.engine.loading}
      value={s.settings.acceleration}
      onChange={(e) =>
        change(
          "prefs",
          { acceleration: e.target.value },
          s.engine.ready ? "已释放模型，下次加载时使用新设置" : undefined,
        )
      }
    >
      <option value="auto">自动（优先 GPU）</option>
      <option value="cpu">仅用 CPU</option>
    </select>
  )
}

export function Models({ state: s, change, busy, shop }: Common & { shop: () => void }) {
  const [deleting, setDeleting] = useState<Model>()
  const [test, setTest] = useState<{
    id: string
    backend: "vulkan" | "cpu"
    ok: boolean
    speed: number
    choice: string
    elapsed: number
  }>()
  const current = s.models.find((m) => m.id === s.selected)
  const ready = s.engine.ready && s.engine.loaded === current?.id
  const free = s.memory.free
  const loadBusy = busy === "load" || busy === "diagnose"
  async function diagnose() {
    if (!current) return
    setTest(undefined)
    const res = await change("diagnose")
    if (res) setTest({ id: current.id, ...res })
  }
  return (
    <div className="page">
      {deleting && (
        <DeleteModel model={deleting} close={() => setDeleting(undefined)} change={change} busy={busy} />
      )}
      <Bar
        title="本地模型"
        description="直接加载本机的 GGUF 文件，推理过程无需联网。"
        action={
          <div className="actions">
            <button className="btn primary" onClick={shop}>
              <Download />
              逛模型商店
            </button>
            <button className="btn" disabled={!!busy} onClick={() => change("import")}>
              <Plus />
              导入模型
            </button>
          </div>
        }
      />
      <section className="meters">
        <div>
          <Cpu />
          <label>推理设备</label>
          <b>
            {!s.engine.available
              ? "引擎缺失"
              : s.engine.loading
                ? s.engine.phase || "加载中"
                : ready
                  ? s.engine.backend === "vulkan"
                    ? "GPU · Vulkan"
                    : "CPU"
                  : s.settings.acceleration === "cpu"
                    ? "仅用 CPU"
                    : "自动选择"}
          </b>
        </div>
        <div>
          <MemoryStick />
          <label>可用内存</label>
          <b>
            {gb(free)} <small>/ {gb(s.memory.total)}</small>
          </b>
        </div>
        <div>
          <Layers />
          <label>上下文长度</label>
          <b>
            {s.settings.ctx.toLocaleString()} <small>tokens</small>
          </b>
        </div>
      </section>
      <div className="device-info">
        <span className="grow" role="status">
          {engineDetail(s)}
        </span>
        <DeviceSelect state={s} change={change} busy={busy} />
      </div>
      <div className="section-head">
        <h3>
          模型库 <small>{s.models.length}</small>
        </h3>
        <span className="grow" />
        <button className="tiny" onClick={() => change("open", { target: "models" })}>
          <FolderOpen />
          模型目录
        </button>
        <button className="tiny" onClick={() => change("scan", {}, "已重新扫描模型和技能")}>
          <RefreshCw />
          刷新
        </button>
      </div>
      {!current && (
        <div className="empty-box">
          <Box size={32} />
          <h3>导入第一个本地模型</h3>
          <p>去商店挑选模型，或选择本地的单文件 GGUF 对话模型。</p>
          <button className="btn" onClick={() => change("import")}>
            选择 .gguf 文件
          </button>
        </div>
      )}
      {s.models.map((m) => (
        <section key={m.id} className={"model-card " + (m.id === current?.id ? "selected" : "")}>
          <div className="model-head">
            <i className="model-icon">
              <Box size={22} />
            </i>
            <div className="grow">
              <b>{m.name}</b>
              <div className="tags">
                <span>{m.arch}</span>
                <span>{m.label || (m.params / 1e9).toFixed(1) + "B"}</span>
                <span>{m.quant}</span>
                <span>{gb(m.bytes)}</span>
                {m.vision && <span>视觉投影</span>}
              </div>
            </div>
            {m.id === current?.id ? (
              <span className="tag">
                <Check />
                当前模型
              </span>
            ) : (
              <button className="btn" onClick={() => change("select", { id: m.id })}>
                选择
              </button>
            )}
            <Pop label="模型选项" align="right below" button={<Ellipsis />}>
              {m.id === current?.id && (
                <ActionRow icon={<ImagePlus />} onClick={() => change("projector")}>
                  添加视觉投影
                </ActionRow>
              )}
              {(m.mm || m.missingProjector) && m.id === current?.id && (
                <ActionRow icon={<X />} onClick={() => change("projector", { clear: true })}>
                  取消视觉投影
                </ActionRow>
              )}
              <ActionRow icon={<Trash2 className="bad" />} onClick={() => setDeleting(m)}>
                <span className="bad">删除模型</span>
              </ActionRow>
            </Pop>
          </div>
          <p className="model-path">{m.path}</p>
          {m.mm && <p className="model-path">视觉投影 · {m.mm}</p>}
          {m.missingProjector && (
            <p className="model-path caution">
              视觉投影不可用，仍可使用文字对话。恢复文件后刷新，或者重新选择投影文件。
              <br />
              {m.missingProjector}
            </p>
          )}
          {m.id === current?.id && (
            <>
              {!ready && free < m.bytes + 400000000 && (
                <p className="caution">可用内存偏低，建议关闭闲置应用或使用更小的量化模型。</p>
              )}
              <div className="model-actions">
                <div className="grow">
                  <span className={"dot " + (ready ? "green" : "")} />
                  {s.engine.loading
                    ? (s.engine.phase || "正在加载") + "…"
                    : loadBusy
                      ? busy === "diagnose"
                        ? "正在校验工具选择…"
                        : "正在加载…"
                      : ready
                        ? s.engine.backend === "vulkan"
                          ? "GPU 加速中"
                          : "CPU 运行中"
                        : "首次使用时自动加载"}
                </div>
                {loadBusy ? (
                  <button className="btn" onClick={() => change("stop")}>
                    取消
                  </button>
                ) : (
                  <>
                    <button className="btn" disabled={!!busy} onClick={diagnose}>
                      <Activity />
                      推理自检
                    </button>
                    <button
                      className={"btn " + (ready ? "" : "primary")}
                      disabled={!!busy}
                      onClick={() =>
                        change(ready ? "unload" : "load", {}, ready ? "已释放模型内存" : "已加载模型")
                      }
                    >
                      {ready ? <Power /> : <Play />}
                      {ready ? "释放内存" : "加载模型"}
                    </button>
                  </>
                )}
              </div>
              {test?.id === m.id && (
                <div className={"result " + (test.ok ? "good" : "bad")}>
                  {test.ok ? <CircleCheck /> : <CircleAlert />}
                  {test.ok ? "工具选择正确" : "工具选择未通过"} · {test.choice} ·{" "}
                  {test.backend === "vulkan" ? "GPU" : "CPU"} · {test.speed.toFixed(1)} tok/s · {test.elapsed}{" "}
                  秒
                </div>
              )}
            </>
          )}
        </section>
      ))}
      {s.errors.map((e) => (
        <Row key={e.path} name={short(e.path)} note={e.error} icon={<CircleAlert />}>
          <button className="tiny" onClick={() => change("remove", { path: e.path })}>
            忽略
          </button>
        </Row>
      ))}
      <section className="help">
        <h3>
          <Info />
          如何添加模型
        </h3>
        <p>
          在模型商店中搜索用途或名称，打开详情并选择「下载并导入」。想直接找到量化文件，可在格式中选
          GGUF。已有文件则点「导入模型」。
        </p>
        <p>支持单文件 GGUF 对话模型。视觉模型可能还需添加配套的视觉投影。仅下载可信来源的权重。</p>{" "}
      </section>
    </div>
  )
}

export function Skills({ state: s, change, start }: Common & { start: (item: Skill) => void }) {
  const [selected, setSelected] = useState<Skill>()
  function toggle(id: string, value: boolean) {
    const list = s.settings.disabled
    change("prefs", {
      disabled: value ? list.filter((x) => x !== id) : [...list, id],
    })
  }
  const disabled = (id: string) => s.settings.disabled.includes(id)
  const mode = s.settings.mode
  const reason = (id: string) => (disabled(id) ? "技能已停用" : skillBlock(id, mode, s.settings.groups))
  const available = s.skills.filter((item) => !reason(item.id)).length
  const tips: Record<string, Record<string, string>> = {
    chat: {
      data: "分析对话中粘贴的表格数据，解释数字和变化。",
      report: "根据对话内容撰写摘要、报告或会议纪要。",
      code: "解释粘贴的代码，提供排错建议与示例。",
    },
    read: {
      organize: "查看文件分布，提出分类和命名建议，保留原文件。",
      desktop: "经确认后查看窗口标题与控件，不点击或输入。",
      code: "阅读项目与源代码，找出问题并说明修改建议。",
      report: "阅读材料，在回复里生成报告，不写入文件。",
      data: "读取 Excel 或 CSV，计算合计、均值和分组结果。",
    },
  }
  return (
    <div className="page">
      <Bar
        title="技能库"
        description={
          "「" + modes[mode][0] + "」下可自动选用 " + available + " 项技能，可组合使用。输入 / 可手动指定。"
        }
        action={
          <div className="actions">
            <button className="btn" title="重新扫描" onClick={() => change("scan", {}, "已刷新技能库")}>
              <RefreshCw />
            </button>
            <button className="btn" onClick={() => change("open", { target: "skills" })}>
              <FolderOpen />
              技能目录
            </button>
          </div>
        }
      />
      <div className="skill-grid">
        {s.skills.map((item) => (
          <section key={item.id} className={"skill-card " + (disabled(item.id) ? "off" : "")}>
            <div className="inline">
              <SkillIcon name={item.id} />
              <b className="grow">{item.name}</b>
              <Switch
                value={!disabled(item.id)}
                label={"启用" + item.name}
                onChange={(v) => toggle(item.id, v)}
              />
            </div>
            <p>{tips[mode]?.[item.id] || item.description}</p>
            <div className="inline">
              <button className="tiny" onClick={() => setSelected(item)}>
                查看说明
                <ChevronRight />
              </button>
              <span className="grow" />
              {reason(item.id) ? (
                <small className="skill-reason">{reason(item.id)}</small>
              ) : (
                <button className="tiny green-text" onClick={() => start(item)}>
                  使用技能
                  <ArrowUpRight />
                </button>
              )}
            </div>
          </section>
        ))}
      </div>
      <details className="help">
        <summary>添加自定义技能</summary>
        <p>
          在技能目录新建一个子文件夹，创建 UTF-8 格式的
          SKILL.md，填写下方内容后点击刷新。名称使用小写英文、数字与连字符。用 triggers
          填写触发词。技能不能提升权限或自行运行脚本。
        </p>
        <pre>
          {
            "---\nname: my-notes\ntitle: 笔记助手\ndescription: 整理本地笔记\ntriggers: [读书笔记, 课堂笔记]\nprompt: 请整理以下笔记\n---\n先阅读原文，提炼重点，再列出后续行动。"
          }
        </pre>
      </details>
      {selected && (
        <Modal title={selected.name} close={() => setSelected(undefined)}>
          <p>
            {selected.builtin ? "内置技能" : "自定义技能"} · /{selected.id}
          </p>
          {!!selected.triggers?.length && <p>自动匹配词 · {selected.triggers.join("、")}</p>}
          <Rich text={selected.body} />
          <div className="actions end">
            <button className="btn primary" onClick={() => start(selected)} disabled={!!reason(selected.id)}>
              {reason(selected.id) || "使用技能"}
            </button>
          </div>
        </Modal>
      )}
    </div>
  )
}
export function Settings({
  state: s,
  change,
  confirm,
  busy,
  notify,
  firstTab = 0,
}: Common & { firstTab?: number }) {
  const [tab, setTab] = useState(firstTab)
  const [memory, setMemory] = useState(s.settings.memory)
  const [newServer, setNew] = useState<Server>()
  const [info, setInfo] = useState("")
  const p = s.settings
  const [provider, setProvider] = useState<"Brave" | "DeepSeek">()
  const searchProvider = p.searchMode === "deep" ? "DeepSeek" : "Brave"
  const save = (q: Partial<Prefs>) => change("prefs", q)
  function select(field: "ctx" | "threads" | "steps" | "output" | "idle", values: number[], unit = "") {
    return (
      <select aria-label={field} value={p[field]} onChange={(e) => save({ [field]: Number(e.target.value) })}>
        {values.map((n) => (
          <option key={n} value={n}>
            {n ? n.toLocaleString() + unit : "从不"}
          </option>
        ))}
      </select>
    )
  }
  const groups = [
    [
      "web",
      "网页检索与浏览",
      "只读和工作区内修改模式可用。仅向检索服务发送公开检索词，阅读结果页时会连接对应网站。",
      Globe2,
    ],
    ["desktop", "桌面控制", "查看真实窗口和控件，操作鼠标与键盘。", Monitor],
    ["shell", "PowerShell", "命令以当前账户运行，能访问工作区外部。", SquareTerminal],
  ] as const
  return (
    <div className="page">
      <Bar title="设置" description="偏好与会话保存在此设备上。" />
      <div className="tabs">
        {["通用", "推理参数", "工具权限", "MCP 扩展"].map((x, i) => (
          <button className={i === tab ? "on" : ""} key={i} onClick={() => setTab(i)}>
            {x}
          </button>
        ))}
      </div>
      {tab === 0 && (
        <>
          <Row name="外观" note="选择界面主题">
            <div className="segments">
              {(
                [
                  ["light", "浅色", Sun],
                  ["dark", "深色", Moon],
                  ["system", "系统", Monitor],
                ] as const
              ).map(([k, t, Icon]) => (
                <button className={k === p.theme ? "on" : ""} key={k} onClick={() => save({ theme: k })}>
                  <Icon />
                  {t}
                </button>
              ))}
            </div>
          </Row>
          <Row name="新会话工作区" note={s.workspace}>
            <button className="btn" onClick={() => change("workspace")}>
              更改目录
            </button>
          </Row>
          <Row name="自动释放模型" note="闲置后释放内存，下次提问会重新加载。">
            {select("idle", [0, 2, 5, 10, 15, 30, 60], " 分钟")}
          </Row>
          <section className="pref">
            <h3>长期偏好</h3>
            <p>每次对话都会附带这些指示。避免放入密码、密钥等隐私内容。</p>
            <textarea
              value={memory}
              maxLength={1200}
              onChange={(e) => setMemory(e.target.value)}
              placeholder="例如，回答尽量简短，写代码时优先用 Python。"
            />
            <div className="actions end">
              <small>{memory.length} / 1200</small>
              <button
                className="btn primary"
                disabled={p.memory === memory.trim()}
                onClick={() => change("prefs", { memory }, "已保存长期偏好")}
              >
                保存偏好
              </button>
            </div>
          </section>
        </>
      )}
      {tab === 1 && (
        <>
          <Row
            name="模型参数上限"
            note="用于下载、导入和加载，不影响商店浏览。换电脑后可调整，调高前请确认内存充足。"
          >
            <select
              aria-label="模型参数上限"
              value={p.modelLimit}
              disabled={!!busy}
              onChange={(e) => save({ modelLimit: Number(e.target.value) })}
            >
              {[4, 8, 14, 32, 70, 0].map((n) => (
                <option key={n} value={n}>
                  {n ? n + "B" : "不限制"}
                </option>
              ))}
            </select>
          </Row>
          <Row
            name="推理设备"
            note={
              engineDetail(s) +
              (s.engine.ready && s.engine.backend === "vulkan" ? "。" : "") +
              "核显与 CPU 共享内存，可用「推理自检」比较速度。"
            }
          >
            <DeviceSelect state={s} change={change} busy={busy} />
          </Row>
          <Row name="CPU 线程" note={"系统有 " + s.memory.threads + " 个逻辑处理器。增加线程不一定更快。"}>
            {select(
              "threads",
              Array.from({ length: s.memory.threads }, (_, i) => i + 1),
            )}
          </Row>
          <Row name="上下文窗口" note="输入和输出共享。较长的上下文会占用更多内存。">
            {select("ctx", [2048, 4096, 6144, 8192, 12288, 16384])}
          </Row>
          <Row name="单步最大输出" note="实际不超过上下文窗口的一半。">
            {select("output", [256, 512, 768, 1024, 1536, 2048, 4096])}
          </Row>
          <Row name="任务步数上限" note="达到限制后停止，避免模型反复调用工具。">
            {select("steps", [4, 8, 12, 16, 20, 30, 40], " 步")}
          </Row>
          <Row name="对话温度" note="任务执行固定使用 0.12，优先保证指令稳定。">
            <input
              aria-label="温度"
              type="range"
              min="0"
              max="1.2"
              step=".05"
              value={p.temperature}
              onChange={(e) => save({ temperature: +e.target.value })}
            />
            <b>{p.temperature.toFixed(2)}</b>
          </Row>
          <p className="help">
            更改推理设备、CPU 线程或上下文会卸载当前模型。内存紧张时，建议优先尝试 2,048 或 4,096 tokens。
          </p>
        </>
      )}
      {tab === 2 && (
        <>
          <section className="help">
            <h3>
              <ShieldCheck />
              授权边界
            </h3>
            <p>
              聊天不调用工具。只读和工作区内修改可读取当前账户能访问的所有本机文件。修改仅限工作区。指定窗口、本轮系统工具需单独授权，技能不会自动提权。
            </p>
          </section>
          <Row
            name="自动新建普通文档"
            note="仅适用于工作区内修改。开启后新建常见文档免确认，覆盖和移动仍需确认。"
          >
            <Switch label="自动新建普通文档" value={p.autoNew} onChange={(v) => save({ autoNew: v })} />
          </Row>
          {groups.map(([id, title, note, Icon]) => (
            <Fragment key={id}>
              <Row name={title} icon={<Icon />} note={note}>
                <Switch
                  label={title}
                  value={p.groups.includes(id)}
                  onChange={(v) =>
                    save({
                      groups: v ? [...p.groups, id] : p.groups.filter((g) => g !== id),
                    })
                  }
                />
              </Row>
              {id === "web" && (
                <>
                  <Row
                    name="检索方式"
                    icon={<Globe2 />}
                    note={
                      !s.searchKeys[searchProvider]
                        ? "请在下方添加 " + searchProvider + " Search 密钥。"
                        : p.searchMode === "deep"
                          ? "仅用 DeepSeek 搜索，按需拆分问题、补查关键词并核对多个站点的原文。"
                          : "仅用 Brave 搜索，自动阅读相关网页并附上来源。"
                    }
                  >
                    <select
                      aria-label="检索方式"
                      value={p.searchMode}
                      disabled={!!s.live || !!busy}
                      onChange={(e) => save({ searchMode: e.target.value as Prefs["searchMode"] })}
                    >
                      <option value="smart">智能搜索</option>
                      <option value="deep">深度调研</option>
                    </select>
                  </Row>
                  {(["Brave", "DeepSeek"] as const).map((name) => (
                    <Row
                      key={name}
                      name={name + " Search"}
                      icon={<ShieldCheck />}
                      note={
                        (s.searchKeys[name] ? "已加密保存 · " : "未配置 · ") +
                        (name === "Brave"
                          ? "智能搜索使用，需 Web search 权限。"
                          : "深度调研使用，回答由本地模型生成。")
                      }
                    >
                      <button
                        className="btn"
                        disabled={!!busy || !!s.live}
                        aria-label={"配置 " + name}
                        onClick={() => setProvider(name)}
                      >
                        {s.searchKeys[name] ? "更换密钥" : "添加密钥"}
                      </button>
                      {s.searchKeys[name] && (
                        <button
                          className="icon"
                          title={"移除 " + name + " 密钥"}
                          disabled={!!busy || !!s.live}
                          onClick={() =>
                            confirm(
                              "移除 " + name + " 密钥？",
                              "仅删除本机保存的密钥。",
                              () => change("removeSearchKey", { provider: name }),
                              "确认移除",
                            )
                          }
                        >
                          <Trash2 />
                        </button>
                      )}
                    </Row>
                  ))}
                  {p.searchMode === "smart" && s.searchKeys.Brave && (
                    <Row name="Brave 内容过滤" note="仅适用于智能搜索。">
                      <select
                        aria-label="Brave 内容过滤"
                        value={p.braveSafe}
                        onChange={(e) => save({ braveSafe: e.target.value as Prefs["braveSafe"] })}
                      >
                        <option value="moderate">适中（默认）</option>
                        <option value="strict">严格</option>
                        <option value="off">关闭</option>
                      </select>
                    </Row>
                  )}
                </>
              )}
            </Fragment>
          ))}
          <Row
            name="允许启动的应用"
            note={"内置记事本、计算器、画图和资源管理器。只能按登记名称启动，每次需要确认。"}
          >
            <button className="btn" onClick={() => change("registerApp")}>
              <Plus />
              添加程序
            </button>
          </Row>
          {p.apps.map((app) => (
            <Row key={app.name} name={app.name} note={app.path}>
              <button className="tiny" onClick={() => change("removeApp", { name: app.name })}>
                移除
              </button>
            </Row>
          ))}
          <Row
            name="紧急停止"
            note={s.hotkey ? "在其他窗口中也可使用此快捷键。" : "全局热键不可用，请使用任务界面的停止按钮。"}
          >
            <kbd>{s.hotkey ? "Ctrl + Alt + F8" : "应用内停止"}</kbd>
          </Row>
          <p className="help">
            模型推理始终在本机。关闭网页工具可停用搜索和网页阅读。「＋」里的本轮系统工具只在本次发送时生效。命令、桌面和
            MCP 具备真实账户权限，可能访问网络和工作区外的数据，执行前请检查内容。
          </p>
        </>
      )}
      {tab === 3 && (
        <>
          <Row name="本地 MCP 服务" note="通过标准输入输出启动，按需加载。">
            <button
              className="btn primary"
              onClick={() => {
                setNew({ name: "", command: "", args: [] })
                setInfo("")
              }}
            >
              <Plus />
              添加服务
            </button>
          </Row>
          {p.servers.map((item) => (
            <Row name={item.name} note={item.command} key={item.name} icon={<Plug />}>
              <button
                className="tiny"
                onClick={() => {
                  setNew(item)
                  setInfo("")
                }}
              >
                配置
              </button>
              <button
                className="icon"
                title="移除"
                onClick={() =>
                  confirm(
                    "移除 MCP 服务？",
                    item.name,
                    () => change("removeServer", { name: item.name }),
                    "移除",
                  )
                }
              >
                <Trash2 />
              </button>
            </Row>
          ))}
          <section className="help">
            <p>
              在任务中指明「使用 MCP
              服务名」。服务程序可访问你的文件与网络，添加前请核实来源。传入的启动参数会保存在本机，切勿填写敏感凭据。
            </p>
          </section>
        </>
      )}
      {provider && (
        <Modal title={provider + " Search 密钥"} close={() => setProvider(undefined)}>
          <p>密钥由当前 Windows 账户加密保存。 仅发送给对应搜索服务，不会交给本地模型。保存时不发起搜索。</p>
          <form
            onSubmit={async (e) => {
              e.preventDefault()
              const field = e.currentTarget.elements.namedItem("secret") as HTMLInputElement
              const next = await change("saveSearchKey", { provider, key: field.value.trim() })
              if (next) {
                field.value = ""
                setProvider(undefined)
                notify("已加密保存 " + provider + " 密钥")
              }
            }}
          >
            <input
              name="secret"
              aria-label="搜索密钥"
              type="password"
              autoComplete="new-password"
              required
              autoFocus
              placeholder="粘贴新的 API 密钥"
            />
            <div className="actions end">
              <button type="button" className="btn" onClick={() => setProvider(undefined)}>
                取消
              </button>
              <button type="submit" className="btn primary" disabled={!!busy}>
                加密保存
              </button>
            </div>
          </form>
        </Modal>
      )}
      {newServer && (
        <Modal title="配置本地服务" close={() => setNew(undefined)}>
          <label>服务名</label>
          <input
            value={newServer.name}
            onChange={(e) => setNew({ ...newServer, name: e.target.value })}
            placeholder="my-tools"
          />
          <label>本地程序路径</label>
          <input
            value={newServer.command}
            onChange={(e) => setNew({ ...newServer, command: e.target.value })}
            placeholder={"C:\\Tools\\server.exe"}
          />
          <label>参数 · 每行一个</label>
          <textarea
            value={newServer.args.join("\n")}
            onChange={(e) =>
              setNew({
                ...newServer,
                args: e.target.value ? e.target.value.split("\n") : [],
              })
            }
          />
          {!!info && <pre>{info}</pre>}
          <p>测试将立即启动程序并读取其工具列表。请先检查程序和参数。</p>
          <div className="actions end">
            <button
              className="btn"
              onClick={async () => {
                try {
                  setInfo("检测中…")
                  setInfo(pretty(await rpc("testServer", newServer)))
                } catch (e) {
                  setInfo(messages(e))
                }
              }}
            >
              启动并测试
            </button>
            <button
              className="btn primary"
              onClick={async () => {
                if (await change("server", newServer)) setNew(undefined)
              }}
            >
              保存
            </button>
          </div>
        </Modal>
      )}
    </div>
  )
}
