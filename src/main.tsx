import '@fontsource-variable/inter'
import { useCallback, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  BriefcaseBusiness,
  Check,
  CircleCheck,
  Clock3,
  LayoutDashboard,
  LockKeyhole,
  Pause,
  Play,
  RefreshCw,
  Settings2,
  Tags,
  Users,
  X,
} from 'lucide-react'
import { call, dateLabel, failure, login, read, statusSchema, type Status } from './client'
import { pages, Workspace, type Page } from './ui'
import { Overview } from './Overview'
import { Applications, JobDrawer } from './Applications'
import { Networking } from './Networking'
import { Settings } from './Settings'
import './style.css'

const icons = {
  Overview: LayoutDashboard,
  Applications: BriefcaseBusiness,
  Networking: Users,
  Settings: Settings2,
}

function route() {
  const [page, section] = location.hash.slice(1).split('/')
  return { page: pages.catch('Overview').parse(page), section }
}

function Brand() {
  return (
    <div className="brand">
      <span>
        <BriefcaseBusiness size={23} strokeWidth={2} />
        <Check size={12} strokeWidth={3} />
      </span>
      Job Bot
    </div>
  )
}

function Dashboard() {
  const [status, setStatus] = useState<Status>()
  const [error, setError] = useState('')
  const [locked, setLocked] = useState(false)
  const [message, setMessage] = useState('')
  const [pending, setPending] = useState(false)
  const [revision, setRevision] = useState(0)
  const [tick, setTick] = useState(0)
  const [{ page, section }, setRoute] = useState(route)
  const [job, setJob] = useState('')

  const changed = useCallback((message?: string) => {
    setRevision((x) => x + 1)
    setMessage(message || '')
  }, [])

  useEffect(() => {
    if (!message) return
    const timer = window.setTimeout(() => setMessage(''), 3600)
    return () => clearTimeout(timer)
  }, [message])

  useEffect(() => {
    const lock = () => {
      setLocked(true)
      setStatus(undefined)
      setJob('')
      setMessage('')
    }
    function navigate() {
      setRoute(route())
      setJob('')
      window.scrollTo(0, 0)
    }
    const poll = () => {
      if (!document.hidden) setTick((x) => x + 1)
    }
    const timer = window.setInterval(poll, 15000)
    window.addEventListener('jobbot-lock', lock)
    window.addEventListener('hashchange', navigate)
    document.addEventListener('visibilitychange', poll)
    return () => {
      window.removeEventListener('jobbot-lock', lock)
      window.removeEventListener('hashchange', navigate)
      document.removeEventListener('visibilitychange', poll)
      clearInterval(timer)
    }
  }, [])

  useEffect(() => {
    if (locked) return
    let active = true
    login()
      .then(() => read('system_status', statusSchema))
      .then((next) => {
        if (active) {
          setStatus(next)
          setError('')
        }
      })
      .catch((e) => {
        if (active) setError(failure(e))
      })
    return () => {
      active = false
    }
  }, [tick, revision, locked])

  function go(next: Page, part?: string) {
    const hash = '#' + next + (part ? '/' + part : '')
    if (hash !== location.hash) history.pushState(null, '', hash)
    setRoute(route())
    setJob('')
    window.scrollTo(0, 0)
  }
  async function control(name: 'set_pause' | 'logout') {
    if (pending) return
    setPending(true)
    try {
      if (name === 'logout') {
        await call('logout')
        window.dispatchEvent(new Event('jobbot-lock'))
      } else {
        setStatus(await read('set_pause', statusSchema, { paused: !status?.paused }))
        changed()
      }
    } catch (e) {
      setError(failure(e))
    } finally {
      setPending(false)
    }
  }
  if (!status || locked)
    return (
      <main className="welcome">
        <Brand />
        {locked || error ? (
          <div className="panel pad stack">
            <LockKeyhole />
            <h1>{locked ? 'Dashboard locked' : 'Connection unavailable'}</h1>
            <p>{locked ? 'Open a new dashboard window on this computer.' : error}</p>
            <code>.\jobbot.ps1 Open</code>
            {!locked && <button onClick={() => changed()}>Try again</button>}
          </div>
        ) : (
          <p role="status">Connecting to the local worker…</p>
        )}
      </main>
    )

  const offline = !!error || status.worker === 'offline'
  const running = !status.paused && !offline
  const { applications, outreach, models, labels } = status.permissions
  const permissionLabel =
    applications || outreach || models
      ? 'Permissions active'
      : labels
        ? 'Gmail labeling on'
        : 'Live actions off'
  return (
    <Workspace.Provider value={{ status, go, inspect: setJob, tick, revision, changed }}>
      <div className="workspace">
        <aside className="sidebar">
          <Brand />
          <nav aria-label="Main">
            {pages.options.map((name) => {
              const Icon = icons[name]
              return (
                <a key={name} aria-current={page === name ? 'page' : undefined} href={'#' + name}>
                  <Icon size={18} />
                  {name}
                </a>
              )
            })}
          </nav>
          <div className="sidebar-foot">
            <button className="shield" onClick={() => go('Settings', 'permissions')}>
              {labels && !applications && !outreach && !models ? <Tags size={16} /> : <Settings2 size={16} />}
              <span>
                {permissionLabel}
                <small>
                  {labels && !applications && !outreach && !models
                    ? 'Applying and sending off'
                    : 'Manage permissions'}
                </small>
              </span>
            </button>
            <button className="quiet" onClick={() => control('logout')} disabled={pending}>
              <LockKeyhole size={15} />
              Lock dashboard
            </button>
          </div>
        </aside>
        <main className="content">
          <header className="page-head">
            <div>
              <h1>{page}</h1>
              <p>
                {new Date(status.day + 'T12:00:00').toLocaleDateString(undefined, {
                  weekday: 'long',
                  month: 'long',
                  day: 'numeric',
                  year: 'numeric',
                })}
              </p>
            </div>
            <div className="controls">
              <span
                className={'indicator ' + (running ? 'online' : 'idle')}
                title={'Last heartbeat ' + dateLabel(status.heartbeat)}
              >
                <i />
                {offline ? 'Offline' : status.paused ? 'Paused' : 'Running'}
              </span>
              <button className="icon refresh" onClick={() => changed()} aria-label="Refresh" title="Refresh">
                <RefreshCw size={16} />
              </button>
              <button disabled={pending || offline || status.restored} onClick={() => control('set_pause')}>
                {status.paused ? <Play size={14} /> : <Pause size={14} />}
                {status.paused ? 'Resume' : 'Pause'}
              </button>
            </div>
          </header>
          {error && (
            <p role="alert" className="notice bad">
              {error}
            </p>
          )}
          {status.restored && (
            <p className="notice">
              This restored copy is locked. Reconcile external history before running the restore review.
            </p>
          )}
          {status.paused && !status.restored && (
            <p className="notice inline">
              <Clock3 size={16} />
              Work is paused. You can continue reviewing records.
            </p>
          )}
          {page === 'Overview' && <Overview />}
          {page === 'Applications' && <Applications key={section} section={section} />}
          {page === 'Networking' && <Networking key={section} section={section} />}
          {page === 'Settings' && <Settings section={section} />}
        </main>
        {job && <JobDrawer key={job} id={job} close={() => setJob('')} />}
        {message && !job && (
          <div role="status" className="toast">
            <CircleCheck size={17} />
            {message}
            <button aria-label="Dismiss" onClick={() => setMessage('')}>
              <X size={15} />
            </button>
          </div>
        )}
      </div>
    </Workspace.Provider>
  )
}

const root = document.getElementById('root')
if (root) createRoot(root).render(<Dashboard />)
