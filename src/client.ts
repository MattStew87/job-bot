export class ApiError extends Error {
  constructor(public status: number, reason: string) { super(reason) }
}

export async function call<T>(name: string, body: object = {}): Promise<T> {
  const response = await fetch('/api/' + name, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Job-Bot': 'dashboard' },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(30000),
  })
  const data = await response.json()
  if (!response.ok) throw new ApiError(response.status, data.error || 'Could not load this view.')
  return data
}

export async function login() {
  const token = new URLSearchParams(location.hash.slice(1)).get('login')
  if (!token) return
  history.replaceState(null, '', location.pathname)
  await call('login', { token })
}

export type Status = {
  worker: 'online' | 'offline'
  paused: boolean
  restored: boolean
  heartbeat: number | null
  permissions: Record<string, boolean>
  connections: Record<string, boolean>
}
