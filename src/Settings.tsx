import { useState } from 'react'
import {
  Archive,
  BookOpen,
  CalendarDays,
  ChevronRight,
  Clock3,
  FileText,
  Filter,
  Globe2,
  KeyRound,
  LockKeyhole,
  LogOut,
  Plus,
  Search,
  UserRound,
  Users,
  WalletCards,
  type LucideIcon,
} from 'lucide-react'
import { z } from 'zod'
import { call, dateLabel, pretty, taskReason } from './client'
import { Alert, Badge, Empty, Find, Loading, Pager, useAction, useApp, useQuery } from './ui'
import {
  Answers,
  Form,
  NumberInput,
  PersonalSettings,
  ResearchSettings,
  field,
  lines,
  numberValue,
} from './Profile'
import { Budget, Usage, Workflows } from './Operations'

type Sections = Record<string, [string, LucideIcon]>
const main: Sections = {
  profile: ['Personal profile', UserRound],
  documents: ['Documents', FileText],
  preferences: ['Job preferences', Filter],
  answers: ['Saved answers', BookOpen],
  networking: ['Networking', Users],
  schedules: ['Schedules', CalendarDays],
  connections: ['Connections', KeyRound],
  permissions: ['Permissions', LockKeyhole],
}
const advanced: Sections = {
  sources: ['Discovery sources', Globe2],
  models: ['Models and costs', WalletCards],
  usage: ['Usage and backups', Archive],
  runs: ['Background tasks', Clock3],
}
const pages = { ...main, ...advanced }

export function Settings({ section }: { section?: string }) {
  const { go, status } = useApp()
  const visible = (key: string) => !status.guided || key !== 'models'
  const choice = section && visible(section) && Object.hasOwn(pages, section) ? section : 'profile'
  function buttons(sections: Sections) {
    return Object.entries(sections)
      .filter(([key]) => visible(key))
      .map(([key, [name, Icon]]) => (
        <button key={key} aria-pressed={choice === key} onClick={() => go('Settings', key)}>
          <Icon size={16} />
          {name}
        </button>
      ))
  }
  return (
    <div className="settings">
      <div className="settings-menu" role="group" aria-label="Settings">
        {buttons(main)}
        <details open={Object.hasOwn(advanced, choice)}>
          <summary>Advanced</summary>
          {buttons(advanced)}
        </details>
      </div>
      <select
        className="settings-select"
        aria-label="Settings section"
        value={choice}
        onChange={(e) => go('Settings', e.target.value)}
      >
        {Object.entries(pages)
          .filter(([key]) => visible(key))
          .map(([key, [name]]) => (
            <option key={key} value={key}>
              {name}
            </option>
          ))}
      </select>
      <section key={choice} className="panel pad stack">
        <h2>{pages[choice][0]}</h2>
        {['profile', 'preferences', 'documents'].includes(choice) && <PersonalSettings section={choice} />}
        {choice === 'answers' && <Answers />}
        {choice === 'networking' && <ResearchSettings />}
        {choice === 'sources' && <Sources />}
        {choice === 'schedules' && <Schedules />}
        {choice === 'connections' && <Connections />}
        {choice === 'permissions' && <Permissions />}
        {choice === 'models' && <Budget />}
        {choice === 'usage' && <Usage />}
        {choice === 'runs' && <Workflows />}
      </section>
    </div>
  )
}

const text = z.string(),
  num = z.number(),
  flag = z.boolean()
const schedule = z.object({
  timezone: text,
  daily: flag,
  daily_time: text,
  platforms: z.array(text),
  saic: flag,
  saic_time: text,
  saic_min_score: num,
  networking: flag,
  networking_time: text,
  inbox: flag,
  inbox_minutes: num,
})
const rules = z.record(text, z.array(text))
const mail = z.object({
  state: text,
  scheduled: flag,
  pending: num,
  label_state: text,
  label_pending: num,
  last_success: num.nullable(),
  next_check: num.nullable(),
})
const sourceList = z.array(
  z.object({
    id: text,
    name: text,
    kind: text,
    locator: text,
    selector: text,
    origin: text,
    enabled: flag,
    trusted: flag,
    last_success: num.nullable(),
    received: num.nullable(),
    failure: text.nullable(),
  }),
)

function Schedules() {
  const { data: s, error } = useQuery('get_schedules', schedule, {}, false)
  const { go, status } = useApp()
  if (!s) return <Loading error={error} />
  return (
    <Form
      button="Save schedules"
      save={(f) => ({
        name: 'save_schedules',
        body: {
          schedules: {
            timezone: field(f, 'timezone'),
            platforms: f.getAll('platforms'),
            daily: f.has('daily'),
            daily_time: field(f, 'daily_time'),
            networking: f.has('networking'),
            networking_time: field(f, 'networking_time'),
            inbox: f.has('inbox'),
            inbox_minutes: numberValue(f, 'inbox_minutes'),
            saic: f.has('saic'),
            saic_time: field(f, 'saic_time'),
            saic_min_score: numberValue(f, 'saic_min_score'),
          },
        },
      })}
    >
      <p>
        Job Bot runs while this computer is on and you’re signed in. If today’s start time has passed, saving
        may start the task now.
      </p>
      <label>
        Time zone
        <input name="timezone" required defaultValue={s.timezone} placeholder="local or America/New_York" />
      </label>
      <div className="schedule-row">
        <div className="schedule-task">
          <label className="check">
            <input type="checkbox" name="daily" defaultChecked={s.daily} />
            Daily search
          </label>
          <small>
            {status.automatic
              ? 'Finds and scores jobs. Job Bot can apply automatically on approved sites.'
              : 'Finds and scores openings for your shortlist.'}
          </small>
        </div>
        <label>
          Search time
          <input type="time" name="daily_time" required defaultValue={s.daily_time} />
        </label>
      </div>
      <fieldset className="inline wrap">
        <legend>Extra searches for Dot</legend>
        {['linkedin', 'indeed', 'wellfound', 'handshake'].map((key, i) => (
          <label className="check" key={key}>
            <input name="platforms" type="checkbox" value={key} defaultChecked={s.platforms.includes(key)} />
            {['LinkedIn', 'Indeed', 'Wellfound', 'Handshake'][i]}
          </label>
        ))}
      </fieldset>
      <div className="schedule-row">
        <div className="schedule-task">
          <label className="check">
            <input type="checkbox" name="networking" defaultChecked={s.networking} />
            Networking research
          </label>
          <small>Queues contact research for Dot. You approve messages before sending.</small>
        </div>
        <label>
          Research time
          <input type="time" name="networking_time" required defaultValue={s.networking_time} />
        </label>
      </div>
      <div className="schedule-row">
        <div className="schedule-task">
          <label className="check">
            <input type="checkbox" name="inbox" defaultChecked={s.inbox} />
            Monitor Gmail
          </label>
          <small>
            {status.permissions.labels
              ? 'Checks for job updates and adds Gmail labels. Messages stay in your inbox.'
              : 'Checks for job updates and matches them to applications.'}
          </small>
        </div>
        <NumberInput
          title="Check every (minutes)"
          name="inbox_minutes"
          value={s.inbox_minutes}
          min={2}
          max={1440}
        />
      </div>
      <div className="inset stack">
        <div className="between wrap">
          <label className="check">
            <input type="checkbox" name="saic" defaultChecked={s.saic} />
            SAIC employer review
          </label>
          <button type="button" className="text" onClick={() => go('Applications', 'saic')}>
            View matches <ChevronRight size={14} />
          </button>
        </div>
        <p>Matches appear in Applications → SAIC. Applications are always manual.</p>
        <div className="form-grid">
          <label>
            Eastern time
            <input type="time" name="saic_time" required defaultValue={s.saic_time} />
          </label>
          <NumberInput title="Minimum score" name="saic_min_score" value={s.saic_min_score} max={100} />
        </div>
      </div>
    </Form>
  )
}

function Permissions() {
  const { status, go } = useApp()
  const action = useAction()
  const p = status.permissions
  const entries: [string, string, boolean, string][] = [
    [
      'applications',
      'Applications',
      p.applications,
      'Submit eligible roles to permitted destinations with the approved résumé.',
    ],
    [
      'email',
      'Gmail sending',
      p.channels.includes('email'),
      'Send newly approved messages and attachments from the connected mailbox.',
    ],
    [
      'linkedin',
      'LinkedIn actions',
      p.channels.includes('linkedin'),
      'Allow one approved message or connection request per handoff.',
    ],
    [
      'labels',
      'Gmail labels',
      p.labels,
      'Label matching messages in Gmail, including recruiter opportunities. Existing labels and Inbox placement stay in place.',
    ],
    ['models', 'Paid API calls', p.models, 'Use selected evidence within the configured daily budgets.'],
  ]
  if (status.guided && p.applications) {
    entries.splice(1, 0, [
      'automatic',
      'Skip shortlist approval',
      status.automatic,
      'Only eligible openings can proceed. Revoked jobs remain blocked.',
    ])
  }
  return (
    <>
      <p>
        Enable each capability yourself from an interactive terminal in the project directory. Any change to
        outreach permissions clears unsent approvals.
      </p>
      {entries
        .filter(([key]) => !status.guided || key !== 'models')
        .map(([key, name, on, description]) => (
          <div className="stack tight row" key={key}>
            <div className="between">
              <strong>{name}</strong>
              <Badge value={on ? 'eligible' : 'off'}>{on ? 'Enabled' : 'Off'}</Badge>
            </div>
            <p>{description}</p>
            {on ? (
              <button
                disabled={action.busy}
                onClick={() =>
                  action.submit('disable_permission', { permission: key }, 'Permission disabled')
                }
              >
                Disable {name.toLowerCase()}
              </button>
            ) : (
              <details>
                <summary>Activation command</summary>
                <code>.\.venv\Scripts\python.exe -m jobbot authorize {key}</code>
              </details>
            )}
          </div>
        ))}
      <Alert error={action.error} />
      <button className="text" onClick={() => go('Settings', 'schedules')}>
        Review schedules
        <ChevronRight size={14} />
      </button>
      <button
        className="mobile-lock"
        onClick={() =>
          action.run(async () => {
            await call('logout')
            window.dispatchEvent(new Event('jobbot-lock'))
          })
        }
      >
        <LogOut size={15} />
        Lock dashboard
      </button>
    </>
  )
}

const connectionNames: Record<string, string> = {
  'gmail-read': 'Gmail read',
  'gmail-send': 'Gmail send',
  'gmail-labels': 'Gmail labels',
  openai: 'OpenAI API',
}

const mailStates: Record<string, string> = {
  idle: 'Waiting',
  reading: 'Checking',
  catching_up: 'Catching up',
  ok: 'Up to date',
  auth_required: 'Reconnect Gmail',
  retry: 'Retry pending',
  off: 'Off',
}

function Connections() {
  const { status } = useApp()
  const action = useAction()
  const { data, error } = useQuery('inbox_status', mail)
  const issuers = useQuery('issuer_rules', rules, {}, false)
  return (
    <>
      <p>Credentials are stored in your Windows account. Reconnect if authorization expires.</p>
      {status.guided && (
        <p>Job fit and written answers use your Codex sign-in. Job Bot pauses at 20% remaining.</p>
      )}
      <div className="connection-list">
        {Object.entries(status.connections)
          .filter(([key]) => !status.guided || key !== 'openai')
          .map(([k, on]) => (
            <div className="between" key={k}>
              <strong>{connectionNames[k] ?? k}</strong>
              <Badge value={on ? 'applied' : 'off'}>{on ? 'Saved' : 'Not connected'}</Badge>
            </div>
          ))}
      </div>
      <details className="connection-help">
        <summary>How to connect</summary>
        <div className="stack">
          <p>
            Set $client to the full path of a private desktop OAuth JSON outside Git. Run only the commands
            for the permissions you want. Use the same mailbox for all grants.
          </p>
          <code>.\.venv\Scripts\python.exe -m jobbot connect-gmail read $client</code>
          <p>
            Optional labels require Google’s broad Gmail modify permission. Job Bot uses this connection only
            to add labels. Enable Gmail labels in Permissions after connecting.
          </p>
          <code>.\.venv\Scripts\python.exe -m jobbot connect-gmail labels $client</code>
          <code>.\.venv\Scripts\python.exe -m jobbot connect-gmail send $client</code>
          {!status.guided && (
            <>
              <p>
                To store an optional API key at a hidden prompt, use the following command. Paid calls and
                sending require separate activation.
              </p>
              <code>.\.venv\Scripts\python.exe -m jobbot provider-key</code>
            </>
          )}
          <p>
            To connect Dot, check Computers in your Dot profile. Ask for a read-only Job Bot health check in
            this Windows checkout.
          </p>
        </div>
      </details>
      <div className="connection-section stack tight">
        <div className="between wrap">
          <h3>Inbox monitor</h3>
          <button
            disabled={action.busy || !status.connections['gmail-read'] || status.paused}
            onClick={() => action.submit('check_inbox', {}, 'Inbox check requested')}
          >
            Check now
          </button>
        </div>
        <p>Checks Gmail for application updates and other job-related mail.</p>
        {data ? (
          <dl className="inset monitor-details">
            <div>
              <dt>Inbox status</dt>
              <dd>
                {status.connections['gmail-read']
                  ? (mailStates[data.state] ?? pretty(data.state))
                  : 'Not connected'}
              </dd>
            </div>
            <div>
              <dt>Messages awaiting review</dt>
              <dd>{data.pending}</dd>
            </div>
            <div>
              <dt>Last successful check</dt>
              <dd>{data.last_success ? dateLabel(data.last_success) : 'Never'}</dd>
            </div>
            <div>
              <dt>Next check</dt>
              <dd>
                {!data.scheduled
                  ? 'Polling is off'
                  : data.next_check
                    ? dateLabel(data.next_check)
                    : 'Not scheduled yet'}
              </dd>
            </div>
            <div>
              <dt>Label status</dt>
              <dd>{mailStates[data.label_state] ?? pretty(data.label_state)}</dd>
            </div>
            <div>
              <dt>Labels pending</dt>
              <dd>{data.label_pending}</dd>
            </div>
          </dl>
        ) : (
          <Loading error={error} />
        )}
      </div>
      <div className="connection-section stack tight">
        <h3>Verification issuers</h3>
        <p>
          Approve verified employer email addresses or domains that may send verification codes. Job Bot also
          checks the recipient and matches the code to a single recent application.
        </p>
        {!issuers.data ? (
          <Loading error={issuers.error} />
        ) : Object.keys(issuers.data).length ? (
          <div className="connection-list">
            {Object.entries(issuers.data).map(([company, values]) => (
              <div className="between" key={company}>
                <div>
                  <strong>{company}</strong>
                  {values.map((value) => (
                    <small key={value}>{value}</small>
                  ))}
                </div>
                <button
                  disabled={action.busy}
                  onClick={() => action.submit('set_issuers', { company, issuers: [] }, 'Issuer removed')}
                >
                  Remove
                </button>
              </div>
            ))}
          </div>
        ) : (
          <p>No approved senders.</p>
        )}
        <details className="connection-help">
          <summary>Add or update approved senders</summary>
          <form
            className="stack"
            onSubmit={async (e) => {
              e.preventDefault()
              const form = e.currentTarget
              const f = new FormData(form)
              if (
                await action.submit(
                  'set_issuers',
                  { company: field(f, 'company'), issuers: lines(field(f, 'issuers')) },
                  'Issuers saved',
                )
              )
                form.reset()
            }}
          >
            <label>
              Employer name
              <input name="company" required />
            </label>
            <label>
              Approved email addresses or domains
              <textarea name="issuers" required rows={3} placeholder="One per line" />
              <small>Saving replaces this employer’s existing list.</small>
            </label>
            <button className="primary" disabled={action.busy}>
              Save issuers
            </button>
          </form>
        </details>
      </div>
      <Alert error={action.error} />
    </>
  )
}

const kinds = [
  'ashby',
  'greenhouse',
  'greenhouse_eu',
  'lever',
  'lever_eu',
  'remotive',
  'rss',
  'careers',
  'listing_page',
  'hn',
  'posting',
]

function Sources() {
  const { data, error } = useQuery('list_sources', sourceList, {}, false)
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(0)
  const [filter, setFilter] = useState('all')
  const [chosen, setChosen] = useState<string[]>([])
  const [edit, setEdit] = useState('')
  const action = useAction()
  if (!data) return <Loading error={error} />
  const subset = data.filter(
    (x) =>
      (x.name + ' ' + x.locator + ' ' + x.kind).toLowerCase().includes(search.trim().toLowerCase()) &&
      (filter === 'all' ||
        (filter === 'enabled' && x.enabled) ||
        (filter === 'off' && !x.enabled) ||
        (filter === 'failed' && x.failure)),
  )
  const current = data.find((x) => x.id === edit)
  const size = 15
  function reset() {
    setPage(0)
    setChosen([])
  }
  async function toggle(enabled: boolean) {
    if (await action.submit('set_sources', { ids: chosen, enabled }, 'Sources updated')) reset()
  }
  return (
    <>
      <p>
        {data.filter((x) => x.enabled).length} of {data.length} enabled. Changes turn off application
        permission. Trust only verified employer sources.
      </p>
      <div className="inline wrap">
        <Find
          value={search}
          label="Find a source"
          onChange={(v) => {
            setSearch(v)
            reset()
          }}
        />
        <select
          aria-label="Source filter"
          value={filter}
          onChange={(e) => {
            setFilter(e.target.value)
            reset()
          }}
        >
          <option value="all">All sources</option>
          <option value="enabled">Enabled</option>
          <option value="off">Disabled</option>
          <option value="failed">Errors</option>
        </select>
        <button onClick={() => setEdit('new')}>
          <Plus size={15} />
          Add source
        </button>
      </div>
      {edit && (
        <form
          key={edit}
          className="inset stack"
          onSubmit={async (e) => {
            e.preventDefault()
            const f = new FormData(e.currentTarget)
            const source = {
              kind: current?.kind || field(f, 'kind'),
              locator: current?.locator || field(f, 'locator'),
              selector: field(f, 'selector'),
              name: field(f, 'name'),
              trusted: f.has('trusted'),
              enabled: f.has('enabled'),
            }
            if (await action.submit('save_source', { source }, 'Source saved')) {
              setEdit('')
              reset()
            }
          }}
        >
          <label>
            Source name
            <input name="name" defaultValue={current?.name} required />
          </label>
          <label>
            Type
            <select name="kind" defaultValue={current?.kind} disabled={!!current}>
              {kinds.map((k) => (
                <option key={k} value={k}>
                  {pretty(k)}
                </option>
              ))}
            </select>
          </label>
          <label>
            Public board ID or HTTPS URL
            <input name="locator" defaultValue={current?.locator} disabled={!!current} required />
          </label>
          <label>
            Link selector for a careers page
            <input name="selector" defaultValue={current?.selector} />
          </label>
          <label className="check">
            <input type="checkbox" name="enabled" defaultChecked={current?.enabled} />
            Enabled
          </label>
          <label className="check">
            <input type="checkbox" name="trusted" defaultChecked={current?.trusted} />
            Verified employer source
          </label>
          <div className="actions">
            <button type="button" onClick={() => setEdit('')}>
              Cancel
            </button>
            <button disabled={action.busy} className="primary">
              Save source
            </button>
          </div>
        </form>
      )}
      {!!chosen.length && (
        <div className="between wrap">
          <strong>{chosen.length} selected</strong>
          <div className="inline">
            <button disabled={action.busy} onClick={() => toggle(true)}>
              Enable
            </button>
            <button disabled={action.busy} onClick={() => toggle(false)}>
              Disable
            </button>
          </div>
        </div>
      )}
      <Alert error={action.error} />
      <div>
        {subset.slice(page, page + size).map((x) => (
          <div className="source row" key={x.id}>
            <input
              type="checkbox"
              aria-label={'Select ' + x.name}
              checked={chosen.includes(x.id)}
              onChange={(e) =>
                setChosen(e.target.checked ? [...chosen, x.id] : chosen.filter((id) => id !== x.id))
              }
            />
            <div>
              <strong>{x.name}</strong>
              <small>
                {x.kind === 'listing_page' ? 'First page' : pretty(x.kind)} ·{' '}
                {x.trusted ? 'Trusted' : 'For review'} ·{' '}
                {x.last_success ? dateLabel(x.last_success) + ' · ' + x.received + ' jobs' : 'No check yet'}
              </small>
              {x.failure && <small className="danger">{taskReason(x.failure)}</small>}
            </div>
            <Badge value={x.enabled ? 'eligible' : 'off'}>{x.enabled ? 'On' : 'Off'}</Badge>
            <button
              className="text"
              onClick={() => {
                setEdit(x.id)
                window.scrollTo(0, 0)
              }}
            >
              Edit
            </button>
          </div>
        ))}
        {!subset.length && <Empty title="No matching sources" icon={Search} />}
        <Pager
          total={subset.length}
          size={size}
          offset={page}
          move={(v) => {
            setPage(v)
            setChosen([])
          }}
        />
      </div>
    </>
  )
}
