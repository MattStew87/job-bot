import { z } from 'zod'

export class ApiError extends Error {
  constructor(
    public status: number,
    reason: string,
  ) {
    super(reason)
  }
}

export async function call(name: string, body: object = {}): Promise<unknown> {
  const response = await fetch('/api/' + name, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-Job-Bot': 'dashboard',
      'X-Job-Bot-Tab': sessionStorage.getItem('jobbot-tab') ?? '',
    },
    body: JSON.stringify(body),
    redirect: 'error',
    mode: 'same-origin',
    signal: AbortSignal.timeout(90000),
  })
  const data: unknown = await response.json()
  if (!response.ok) {
    const result = z.object({ error: z.string() }).safeParse(data)
    if (response.status === 401) {
      sessionStorage.removeItem('jobbot-tab')
      window.dispatchEvent(new Event('jobbot-lock'))
    }
    throw new ApiError(response.status, result.success ? result.data.error : 'Could not load this view.')
  }
  if (name === 'logout') sessionStorage.removeItem('jobbot-tab')
  return data
}

export async function read<T>(name: string, schema: z.ZodType<T>, body: object = {}): Promise<T> {
  const data = schema.safeParse(await call(name, body))
  if (!data.success)
    throw new Error('Unexpected response from ' + name.replaceAll('_', ' ') + '. Refresh Job Bot.')
  return data.data
}

export async function login() {
  const token = new URLSearchParams(location.hash.slice(1)).get('login')
  if (!token) return
  history.replaceState(null, '', location.pathname)
  const { tab } = await read('login', z.object({ tab: z.string() }), { token })
  sessionStorage.setItem('jobbot-tab', tab)
}

export const statusSchema = z.object({
  guided: z.boolean().default(false),
  automatic: z.boolean().default(false),
  worker: z.enum(['online', 'offline']),
  heartbeat: z.number().nullable(),
  day: z.string(),
  paused: z.boolean(),
  restored: z.boolean(),
  schema: z.number(),
  permissions: z.object({
    applications: z.boolean(),
    outreach: z.boolean(),
    models: z.boolean(),
    labels: z.boolean(),
    channels: z.array(z.string()),
  }),
  connections: z.record(z.string(), z.boolean()),
})
export type Status = z.infer<typeof statusSchema>

export function failure(error: unknown) {
  if (error instanceof DOMException && error.name === 'TimeoutError')
    return 'The request timed out. Check history before repeating an action.'
  if (error instanceof TypeError) return 'The local worker is unreachable. Check Job Bot and refresh.'
  return error instanceof Error ? error.message : 'Could not complete the request.'
}

export function safeLink(value?: string | null) {
  if (!value) return
  try {
    const url = new URL(value)
    if (url.protocol === 'https:' && !url.username && !url.password) return url.href
  } catch {
    return
  }
}

export function taskReason(reason: string) {
  if (reason === 'Source returned HTTP 404.') return 'The job board address was not found (HTTP 404).'
  if (reason === 'Source returned HTTP 429.') return 'The site limited requests (HTTP 429).'
  if (reason === 'Source returned HTTP 202.') return 'The site has not returned a job list yet (HTTP 202).'
  if (reason === 'Codex could not return a verified assessment. The search is saved.')
    return 'Codex stopped before it could verify this batch. Retry to continue the saved search.'
  return reason
}

export function pretty(value: string) {
  return value.charAt(0).toUpperCase() + value.slice(1).replaceAll('_', ' ')
}

export function dateLabel(stamp?: number | string | null, clock = true) {
  if (!stamp) return '—'
  const date = new Date(typeof stamp === 'number' ? stamp * 1000 : stamp)
  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    year: date.getFullYear() !== new Date().getFullYear() ? 'numeric' : undefined,
    hour: clock ? 'numeric' : undefined,
    minute: clock ? '2-digit' : undefined,
  })
}

export function pay(low?: number | null, high?: number | null) {
  const money = (n: number) => '$' + n.toLocaleString('en-US')
  if (low && high) return low === high ? money(low) : money(low) + ' – ' + money(high)
  return low ? 'From ' + money(low) : high ? 'Up to ' + money(high) : ''
}

export const docSchema = z.object({
  id: z.string(),
  name: z.string(),
  kind: z.string(),
  approved: z.number(),
})
export type DocumentInfo = z.infer<typeof docSchema>
