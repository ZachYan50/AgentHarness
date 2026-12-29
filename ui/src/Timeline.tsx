import {
  memo,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from "react"
import { ChevronDown, MessageSquare } from "lucide-react"
import { ActionRow, Entry, Modal } from "./components"
import { messages, rpc, stamp, type RecordItem, type Session } from "./types"

type Hit = { seq: number; kind: "user" | "answer"; prefix: string; match: string; suffix: string }
type SessionPage = {
  items: Session[]
  cursor: [number, number, string] | null
  matches?: Record<string, Hit>
}
type Totals = { count: number; total: number; time: number }
type EventPage = {
  session: Session
  items: RecordItem[]
  more: boolean
  earlier: Totals
}
const empty: RecordItem[] = []

function SearchExcerpt({ sid, hit }: { sid: string; hit: Hit }) {
  const [opened, setOpened] = useState(false)
  const [text, setText] = useState<string>()
  const [error, setError] = useState("")
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!opened || text !== undefined) return
    let cancelled = false
    setError("")
    rpc<string>("messageText", { sid, seq: hit.seq })
      .then((value) => {
        if (!cancelled) setText(value)
      })
      .catch((e) => {
        if (!cancelled) setError(messages(e))
      })
    return () => {
      cancelled = true
    }
  }, [opened, text, sid, hit.seq])
  const index = text?.indexOf(hit.match) ?? -1
  useLayoutEffect(() => {
    const panel = box.current
    const mark = panel?.querySelector("mark")
    if (panel && mark) panel.scrollTop = mark.offsetTop - 44
  }, [opened, text])
  return (
    <div className="search-excerpt">
      <button
        aria-expanded={opened}
        onClick={() => setOpened(!opened)}
        title={opened ? "收起原文" : "展开原文"}
      >
        <span>
          {hit.kind === "user" ? "提问" : "回复"} · {hit.prefix}
          <mark>{hit.match}</mark>
          {hit.suffix}
        </span>
        <ChevronDown size={15} />
      </button>
      {opened && (
        <div className="search-original" ref={box} tabIndex={0}>
          {error ||
            (text === undefined ? (
              "正在读取原文…"
            ) : index < 0 ? (
              text
            ) : (
              <>
                {text.slice(0, index)}
                <mark>{hit.match}</mark>
                {text.slice(index + hit.match.length)}
              </>
            ))}
        </div>
      )}
    </div>
  )
}

export function SessionFinder({ close, open }: { close: () => void; open: (sid: string) => void }) {
  const [query, setQuery] = useState("")
  const [page, setPage] = useState<SessionPage>()
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState("")
  const version = useRef(0)
  const fetchPage = useCallback(async (q: string, cursor: SessionPage["cursor"], id: number) => {
    setLoading(true)
    setError("")
    try {
      const result = await rpc<SessionPage>("sessionPage", { q, cursor })
      if (id !== version.current) return
      setPage((old) => {
        if (!cursor || !old) return result
        const seen = new Set(old.items.map((x) => x.id))
        return {
          ...result,
          matches: { ...old.matches, ...result.matches },
          items: [...old.items, ...result.items.filter((x) => !seen.has(x.id))],
        }
      })
    } catch (e) {
      if (id === version.current) setError(messages(e))
    } finally {
      if (id === version.current) setLoading(false)
    }
  }, [])
  useEffect(() => {
    const id = ++version.current
    setPage(undefined)
    setError("")
    setLoading(true)
    const timer = window.setTimeout(() => void fetchPage(query, null, id), query ? 200 : 0)
    return () => {
      ++version.current
      window.clearTimeout(timer)
    }
  }, [query, fetchPage])
  return (
    <Modal title="搜索会话" close={close}>
      <input
        autoFocus
        placeholder="输入标题或对话关键词"
        maxLength={200}
        value={query}
        onChange={(e) => setQuery(e.target.value)}
      />
      <div className="search-list" aria-busy={loading}>
        {page?.items.map((x) => (
          <div key={x.id} className="search-result">
            <ActionRow
              icon={<MessageSquare />}
              right={<small>{stamp(x.updated)}</small>}
              onClick={() => open(x.id)}
            >
              {x.title}
            </ActionRow>
            {page.matches?.[x.id] && <SearchExcerpt sid={x.id} hit={page.matches[x.id]} />}
          </div>
        ))}
        {error && <p role="alert">{error}</p>}
        {!error && !loading && !page?.items.length && <p>没有匹配的会话</p>}
        {loading && <p role="status">正在查找…</p>}
        {!loading && (page?.cursor || error) && (
          <button
            className="tiny more-records"
            onClick={() => void fetchPage(query, page?.cursor ?? null, version.current)}
          >
            {error ? "重试" : "加载更多会话"}
          </button>
        )}
      </div>
    </Modal>
  )
}

function recordStats(events: RecordItem[], earlier?: Totals) {
  const usage: Record<string, { n: number; speed: number }> = {}
  let { total, count, time } = earlier ?? { total: 0, count: 0, time: 0 }
  const undone = new Set<string>()
  for (const e of events) {
    if (e.kind === "usage" && e.turn) {
      const n = (e.inputs || 0) + (e.outputs || 0)
      usage[e.turn] = { n: (usage[e.turn]?.n || 0) + n, speed: e.speed || 0 }
      total += n
      time += e.elapsed || 0
    }
    if (e.kind === "tool") count++
    if (e.kind === "undo" && e.undoId) undone.add(e.undoId)
  }
  return { usage, total, count, time, undone }
}

export function useTimeline(sid: string, body: RefObject<HTMLDivElement | null>, tail: RefObject<boolean>) {
  const [page, setPage] = useState<EventPage>()
  const [error, setError] = useState("")
  const [loading, setLoading] = useState(false)
  const [attempt, retry] = useState(0)
  const version = useRef(0)
  const anchor = useRef<{ height: number; top: number; first: number } | null>(null)
  const latest = useRef(0)
  const current = page?.session.id === sid ? page : undefined
  const events = current?.items ?? empty
  const stats = useMemo(() => recordStats(events, current?.earlier), [events, current?.earlier])

  useEffect(() => {
    const id = ++version.current
    setLoading(false)
    setError("")
    setPage(undefined)
    anchor.current = null
    if (!sid) return
    rpc<EventPage>("eventPage", { sid })
      .then((result) => {
        if (id === version.current) setPage(result)
      })
      .catch((e) => {
        if (id === version.current) setError(messages(e))
      })
    return () => {
      ++version.current
    }
  }, [sid, attempt])

  useLayoutEffect(() => {
    latest.current = events.at(-1)?.seq || 0
    const old = anchor.current
    if (old && old.first === events[0]?.seq && body.current) {
      body.current.scrollTop = old.top + body.current.scrollHeight - old.height
      anchor.current = null
    }
  }, [events, body])

  const older = async () => {
    if (!current) {
      retry((x) => x + 1)
      return
    }
    if (!current.more || loading) return
    const id = version.current
    const before = current.items[0].seq
    setLoading(true)
    setError("")
    try {
      const result = await rpc<EventPage>("eventPage", { sid, before })
      if (id !== version.current) return
      if (body.current && result.items.length) {
        tail.current = false
        anchor.current = {
          height: body.current.scrollHeight,
          top: body.current.scrollTop,
          first: result.items[0].seq,
        }
      }
      setPage((prev) =>
        prev?.session.id === sid && prev.items[0]?.seq === before
          ? { ...result, session: prev.session, items: [...result.items, ...prev.items] }
          : prev,
      )
    } catch (e) {
      if (id === version.current) setError(messages(e))
    } finally {
      if (id === version.current) setLoading(false)
    }
  }
  const append = useCallback(
    (items: RecordItem[]) => {
      if (!items.length) return
      setPage((prev) => {
        if (!prev || prev.session.id !== sid) return prev
        const last = prev.items.at(-1)?.seq || 0
        const fresh = items.filter((e) => e.seq > last)
        return fresh.length ? { ...prev, items: [...prev.items, ...fresh] } : prev
      })
    },
    [sid],
  )
  return {
    events,
    stats,
    append,
    updateSession: (item: Session) =>
      setPage((prev) => (prev?.session.id === item.id ? { ...prev, session: item } : prev)),
    latest,
    session: current?.session,
    ready: !sid || !!current,
    more: current?.more,
    older,
    loading,
    error,
  }
}

// Keep callbacks current without rebuilding the whole transcript on every token.
type Actions = {
  open: (path: string) => void
  undo: (e: RecordItem) => void
  source: (seq: number, id: number) => void
  suggest: (e: RecordItem) => void
  retry: (text: string) => void
}
export function useLogActions(actions: Actions) {
  const latest = useRef(actions)
  useLayoutEffect(() => {
    latest.current = actions
  })
  return useMemo<Actions>(
    () => ({
      open: (path) => latest.current.open(path),
      undo: (e) => latest.current.undo(e),
      source: (seq, id) => latest.current.source(seq, id),
      suggest: (e) => latest.current.suggest(e),
      retry: (text) => latest.current.retry(text),
    }),
    [],
  )
}
export const Transcript = memo(function Transcript({
  sid,
  events,
  stats,
  actions,
}: {
  sid: string
  events: RecordItem[]
  stats: ReturnType<typeof recordStats>
  actions: Actions
}) {
  let user = ""
  return events.map((e) => {
    if (e.kind === "user") user = e.text || ""
    const prompt = user
    if (e.kind === "usage") return null
    return (
      <Entry
        key={e.seq}
        sid={sid}
        e={e}
        undone={stats.undone}
        open={actions.open}
        undo={actions.undo}
        source={actions.source}
        suggest={actions.suggest}
        stats={stats.usage[e.turn || ""]}
        retry={() => actions.retry(prompt)}
      />
    )
  })
})
