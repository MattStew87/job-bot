import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import {
  ArrowUpRight,
  ChevronLeft,
  ChevronRight,
  Download,
  Inbox,
  Search,
  X,
  type LucideIcon,
} from 'lucide-react'
import { z } from 'zod'
import { call, failure, pretty, read, safeLink, type Status } from './client'

export const pages = z.enum(['Overview', 'Applications', 'Networking', 'Settings'])
export type Page = z.infer<typeof pages>
type AppContext = {
  status: Status
  tick: number
  revision: number
  go: (page: Page, section?: string) => void
  inspect: (jobId: string) => void
  changed: (message?: string) => void
}

export const Workspace = createContext<AppContext | null>(null)

export function useApp() {
  const app = useContext(Workspace)
  if (!app) throw new Error('Dashboard session unavailable.')
  return app
}

export function useQuery<T>(name: string, schema: z.ZodType<T>, params: object = {}, live = true) {
  const { tick, revision } = useApp()
  const encoded = JSON.stringify(params)
  const key = name + encoded
  const [query, setQuery] = useState<{ key: string; data?: T; error?: string }>({ key })
  const refresh = live ? tick : 0
  useEffect(() => {
    let active = true
    read(name, schema, JSON.parse(encoded))
      .then((data) => {
        if (active) setQuery({ key, data })
      })
      .catch((error) => {
        if (active) setQuery({ key, error: failure(error) })
      })
    return () => {
      active = false
    }
  }, [name, key, encoded, refresh, revision, schema])
  return query.key === key ? query : { key }
}

export function useAction() {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const lock = useRef(false)
  const { changed } = useApp()
  async function run(task: () => Promise<unknown>, message?: string) {
    if (lock.current) return false
    lock.current = true
    setBusy(true)
    setError('')
    try {
      await task()
      changed(message)
      return true
    } catch (e) {
      setError(failure(e))
      return false
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  function submit(name: string, body: object = {}, message?: string) {
    return run(() => call(name, body), message)
  }
  return { run, submit, busy, error }
}

export function Alert({ error }: { error?: string }) {
  return error ? (
    <p role="alert" className="notice bad">
      {error}
    </p>
  ) : null
}

export function Loading({ error }: { error?: string }) {
  return error ? (
    <Alert error={error} />
  ) : (
    <p role="status" className="loading">
      Loading…
    </p>
  )
}

export function Empty({
  title,
  children,
  icon: Icon = Inbox,
}: {
  title: string
  children?: ReactNode
  icon?: LucideIcon
}) {
  return (
    <div className="empty">
      <Icon size={24} />
      <strong>{title}</strong>
      {children}
    </div>
  )
}

export function Dialog({
  title,
  children,
  close,
  drawer = false,
}: {
  title: string
  children: ReactNode
  close: () => void
  drawer?: boolean
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const element = ref.current
    element?.showModal()
    return () => element?.close()
  }, [])
  return (
    <dialog
      ref={ref}
      aria-label={title}
      className={drawer ? 'drawer' : ''}
      onCancel={(e) => {
        e.preventDefault()
        close()
      }}
    >
      <div className="dialog-head">
        <h2>{title}</h2>
        <button className="icon" aria-label="Close" onClick={close}>
          <X size={19} />
        </button>
      </div>
      <div className="dialog-body">{children}</div>
    </dialog>
  )
}

export function Tabs({
  items,
  current,
  choose,
  label,
}: {
  items: Record<string, string>
  current: string
  choose: (key: string) => void
  label: string
}) {
  return (
    <div className="tabs" role="group" aria-label={label}>
      {Object.entries(items).map(([key, name]) => (
        <button key={key} aria-pressed={key === current} onClick={() => choose(key)}>
          {name}
        </button>
      ))}
    </div>
  )
}

export function Find({
  label,
  value,
  onChange,
}: {
  label: string
  value: string
  onChange: (query: string) => void
}) {
  return (
    <label className="find">
      <Search size={16} />
      <input
        type="search"
        value={value}
        maxLength={300}
        placeholder={label}
        aria-label={label}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  )
}

export function Pager({
  offset,
  size,
  total,
  move,
}: {
  offset: number
  size: number
  total: number
  move: (offset: number) => void
}) {
  if (!offset && total <= size) return null
  return (
    <div className="pager">
      <span>
        {Math.min(offset + 1, total)}–{Math.min(total, offset + size)} of {total.toLocaleString()}
      </span>
      <button aria-label="Previous page" disabled={!offset} onClick={() => move(Math.max(0, offset - size))}>
        <ChevronLeft size={16} />
      </button>
      <button aria-label="Next page" disabled={offset + size >= total} onClick={() => move(offset + size)}>
        <ChevronRight size={16} />
      </button>
    </div>
  )
}

export function LinkOut({ url, children }: { url?: string | null; children: ReactNode }) {
  const link = safeLink(url)
  return link ? (
    <a href={link} target="_blank" rel="noreferrer">
      {children}
      <ArrowUpRight size={14} />
    </a>
  ) : (
    <span>{children}</span>
  )
}

const downloadSchema = z.object({ name: z.string(), content: z.string() })

export function FileLink({ id, name }: { id: string; name: string }) {
  const [error, setError] = useState('')
  async function download() {
    try {
      const data = await read('get_document', downloadSchema, { document_id: id })
      const file = new Blob([Uint8Array.from(atob(data.content), (ch) => ch.charCodeAt(0))], {
        type: 'application/pdf',
      })
      const link = document.createElement('a')
      link.href = URL.createObjectURL(file)
      link.download = data.name
      link.click()
      setTimeout(() => URL.revokeObjectURL(link.href), 30000)
      setError('')
    } catch (e) {
      setError(failure(e))
    }
  }
  return (
    <>
      <button className="text" onClick={download} type="button">
        <Download size={15} />
        {name}
      </button>
      <Alert error={error} />
    </>
  )
}

const names: Record<string, string> = {
  review: 'For review',
  ready: 'Queued',
  held: 'On hold',
  needs_answer: 'Needs answer',
  in_progress: 'In progress',
  awaiting_confirmation: 'Awaiting confirmation',
  recovery: 'Recovery',
  waiting_dot: 'Waiting for Dot',
  insufficient: 'Missing details',
  clarify: 'Check fit',
  unsuitable: 'Excluded',
  approved: 'Approved',
  eligible: 'Eligible',
  needs_scheduling: 'Needs scheduling',
  scheduled: 'Scheduled',
  awaiting_outcome: 'Awaiting outcome',
  linkedin_connection: 'Connection request',
  linkedin_message: 'LinkedIn message',
  linkedin_unable_to_check: 'LinkedIn check unavailable',
  verification: 'Verification',
}

export function label(key: string) {
  return names[key] ?? pretty(key)
}

export function Badge({ value, children }: { value: string; children?: ReactNode }) {
  return <span className={'badge ' + value}>{children ?? label(value)}</span>
}

export function Avatar({ name }: { name: string }) {
  const letters = name
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((s) => s[0])
    .join('')
    .toUpperCase()
  return (
    <span aria-hidden className={'avatar tone-' + ((name.charCodeAt(0) + name.length) % 5)}>
      {letters}
    </span>
  )
}
