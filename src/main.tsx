import '@fontsource-variable/inter'
import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { BriefcaseBusiness, Pause, Play } from 'lucide-react'
import { ApiError, call, login, type Status } from './client'
import './style.css'

type Activity = {id: number, kind: string, at: number}

function Dashboard() {
  const [status, setStatus] = useState<Status>()
  const [activity, setActivity] = useState<Activity[]>([])
  const [error, setError] = useState('')
  const [locked, setLocked] = useState(false)
  function fail(e: unknown) {
    if (e instanceof ApiError && e.status === 401) setLocked(true)
    setError(e instanceof Error ? e.message : 'Could not connect.')
  }
  async function refresh() {
    setStatus(await call<Status>('system_status'))
    setActivity(await call<Activity[]>('recent_activity'))
    setError('')
  }
  useEffect(() => {
    login().then(refresh).catch(fail)
    const timer = window.setInterval(() => {
      if (!document.hidden) refresh().catch(fail)
    }, 10000)
    return () => clearInterval(timer)
  }, [])
  return <main>
    <div className="brand"><BriefcaseBusiness size={22} /> Job Bot</div>
    {error && <p role="alert">{error}</p>}
    {locked && <p>Use the Open command on this computer to sign in.</p>}
    {status && !locked && <>
      <header><div><h1>Overview</h1>
        <p>Worker {status.worker} · {status.paused ? 'Paused' : 'Ready'}</p></div>
        <button onClick={() => call('set_pause', { paused: !status.paused }).then(refresh).catch(fail)}>
          {status.paused ? <Play size={16} /> : <Pause size={16} />}
          {status.paused ? 'Resume' : 'Pause'}
        </button>
      </header>
      <section><h2>Recent activity</h2>
        {!activity.length && <p>Activity will appear when you start a workflow.</p>}
        {activity.map(a => <p key={a.id}>{a.kind.replaceAll('_', ' ')} · {new Date(a.at * 1000).toLocaleString()}</p>)}
      </section>
    </>}
  </main>
}

createRoot(document.getElementById('root')!).render(<Dashboard />)
