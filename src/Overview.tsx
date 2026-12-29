import {
  ArrowRight,
  BadgeCheck,
  BriefcaseBusiness,
  CalendarDays,
  CheckCircle2,
  ChevronRight,
  Circle,
  CircleHelp,
  Clock3,
  FileCheck2,
  FileText,
  Inbox,
  ListFilter,
  Mail,
  MessageSquareText,
  Search,
  Send,
  ShieldAlert,
  UserRound,
  Users,
  type LucideIcon,
} from 'lucide-react'
import { z } from 'zod'
import { dateLabel, pretty } from './client'
import { Alert, Empty, Loading, useAction, useApp, useQuery, type Page } from './ui'

const num = z.number()
const counts = z.object({
  date: z.string(),
  evaluated: num,
  confirmed: num,
  attempted: num,
  drafts: num,
  interviews: num,
})
const overview = z.object({
  today: counts,
  week: z.array(counts),
  setup: z.object({ profile: z.boolean(), resume: z.boolean(), preferences: z.boolean() }),
  waiting: z.object({
    questions: num,
    drafts: num,
    holds: num,
    uncertain: num,
    recovery: num,
    mail: num,
    deliveries: num,
    clarify: num,
  }),
  work: z.object({
    applying: num,
    researching: num,
    queued: num,
    waiting_dot: num,
    blocked: num,
    setup: num,
  }),
  networking: z.object({ ready: num, target: num, shortfall: num, status: z.string() }).nullable(),
  search: z
    .object({
      status: z.string(),
      qualified: num,
      target: num,
      evaluated: num,
      shortfall: num,
      failures: num.optional(),
    })
    .nullable(),
  mail: z.object({ state: z.string(), last_success: num.nullable(), scheduled: z.boolean() }),
  activity: z.array(
    z.object({
      id: num,
      kind: z.string(),
      at: num,
      company: z.string().nullable(),
      title: z.string().nullable(),
      job_id: z.string().nullable(),
    }),
  ),
})

type OverviewData = z.infer<typeof overview>
type Destination = [string, LucideIcon, Page, string]
const metrics: Record<'evaluated' | 'confirmed' | 'drafts' | 'interviews', Destination> = {
  evaluated: ['Jobs evaluated', Search, 'Applications', 'evaluated_today'],
  confirmed: ['Confirmed applications', FileCheck2, 'Applications', 'confirmed_today'],
  drafts: ['Drafts prepared', MessageSquareText, 'Networking', 'today'],
  interviews: ['Interview invitations', CalendarDays, 'Applications', 'invitations_today'],
}
const tasks: Record<keyof OverviewData['waiting'], Destination> = {
  questions: ['Application questions', CircleHelp, 'Applications', 'questions'],
  drafts: ['Messages to approve', Send, 'Networking', 'review'],
  uncertain: ['Submissions to verify', ShieldAlert, 'Applications', 'awaiting_confirmation'],
  deliveries: ['Deliveries to verify', Mail, 'Networking', 'uncertain'],
  recovery: ['Applications to recover', Clock3, 'Applications', 'recovery'],
  mail: ['Inbox matches to review', Inbox, 'Applications', 'inbox'],
  holds: ['Networking holds', Users, 'Applications', 'held'],
  clarify: ['Roles to assess', ListFilter, 'Applications', 'clarify'],
}
const setup = [
  {
    key: 'profile',
    name: 'Add your profile',
    note: 'Contact details, skills and experience',
    section: 'profile',
    icon: UserRound,
  },
  {
    key: 'preferences',
    name: 'Set job preferences',
    note: 'Target roles, location and salary',
    section: 'preferences',
    icon: ListFilter,
  },
  {
    key: 'resume',
    name: 'Approve a résumé',
    note: 'Choose the PDF to use for applications',
    section: 'documents',
    icon: FileText,
  },
] satisfies {
  key: keyof OverviewData['setup']
  name: string
  note: string
  section: string
  icon: LucideIcon
}[]

function Cards({ data }: { data: OverviewData }) {
  const { go } = useApp()
  function metric(key: keyof typeof metrics) {
    const [name, Icon, page, section] = metrics[key]
    const values = data.week.map((day) => day[key])
    const max = Math.max(1, ...values)
    return (
      <button key={key} className={'stat ' + key} onClick={() => go(page, section)}>
        <span className="stat-title">
          <span className="symbol">
            <Icon size={17} />
          </span>
          {name}
        </span>
        <span className="between">
          <strong>{data.today[key].toLocaleString()}</strong>
          <span className="spark" title={'Last seven days · ' + values.join(', ')} aria-hidden>
            {values.map((value, i) => (
              <i key={i} style={{ height: Math.max(2, (26 * value) / max) }} />
            ))}
          </span>
        </span>
      </button>
    )
  }
  return (
    <section>
      <div className="between">
        <h2>Today</h2>
        <small>Bars show the past 7 days</small>
      </div>
      <div className="panel stats">
        {metric('evaluated')}
        {metric('confirmed')}
        {metric('drafts')}
        {metric('interviews')}
      </div>
    </section>
  )
}

function Attention({ data }: { data: OverviewData }) {
  const { go } = useApp()
  const counts: Record<string, number> = data.waiting
  const waiting = Object.entries(tasks).filter(([key]) => counts[key] > 0)
  const todo = setup.filter((item) => !data.setup[item.key])
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>Needs you</h2>
        {waiting.length > 0 && (
          <small>
            {waiting.length} {waiting.length === 1 ? 'category' : 'categories'}
          </small>
        )}
      </div>
      {waiting.map(([key, [title, Icon, page, section]]) => {
        return (
          <button className="line" key={key} onClick={() => go(page, section)}>
            <Icon size={18} />
            <span>{title}</span>
            <b className="count">{counts[key]}</b>
            <ChevronRight size={16} />
          </button>
        )
      })}
      {todo.length > 0 && (
        <div className="setup">
          <div className="between">
            <h3>Finish setup</h3>
            <small>{3 - todo.length} of 3 complete</small>
          </div>
          {setup.map(({ name, note, key, section, icon: Icon }) => (
            <button className="line" key={key} onClick={() => go('Settings', section)}>
              <span className="symbol">
                <Icon size={17} />
              </span>
              <span>
                {name}
                <small>{note}</small>
              </span>
              {data.setup[key] ? <CheckCircle2 size={19} className="success" /> : <Circle size={18} />}
            </button>
          ))}
        </div>
      )}
      {!todo.length && !waiting.length && (
        <Empty icon={BadgeCheck} title="All caught up">
          <p>Questions, approvals and holds will appear here.</p>
        </Empty>
      )}
    </section>
  )
}

function Progress({ data }: { data: OverviewData }) {
  const { status, go } = useApp()
  const action = useAction()
  const { search, work, mail, networking } = data
  const active = search?.status === 'active'
  const ready = status.connections['gmail-read']
  const state = !ready
    ? 'Disconnected'
    : !mail.scheduled
      ? 'Off'
      : status.paused
        ? 'Paused'
        : mail.state === 'ok'
          ? 'Active'
          : pretty(mail.state)
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>In progress</h2>
        <button className="text" onClick={() => go('Settings', 'runs')}>
          Workflows <ArrowRight size={14} />
        </button>
      </div>
      <div className="search-state">
        <div className="between">
          <h3>Daily search</h3>
          {search ? (
            <strong>
              {search.qualified} / {search.target} matches
            </strong>
          ) : (
            <button
              className="text"
              disabled={action.busy || status.paused}
              onClick={() => {
                if (!data.setup.preferences) go('Settings', 'preferences')
                else void action.submit('start_daily_search', {}, 'Daily search started')
              }}
            >
              {data.setup.preferences ? 'Start search' : 'Set preferences'} <ArrowRight size={14} />
            </button>
          )}
        </div>
        {search && <progress max={search.target} value={search.qualified} aria-label="Daily search goal" />}
        <p>
          {!search
            ? 'No search started today.'
            : active
              ? 'Checking sources and ranking openings.'
              : search.status === 'complete'
                ? search.evaluated +
                  ' evaluated · ' +
                  (search.shortfall ? search.shortfall + ' below target' : 'Target reached')
                : pretty(search.status)}
          {search?.failures ? ' · ' + search.failures + ' failed sources' : ''}
        </p>
        <Alert error={action.error} />
      </div>
      {work.applying + work.queued > 0 && (
        <button className="line" onClick={() => go('Applications', 'in_progress')}>
          <BriefcaseBusiness size={17} />
          <span>Applications</span>
          <small>
            {work.applying} active · {Math.max(0, work.queued - work.setup)} queued
          </small>
        </button>
      )}
      {work.setup > 0 && (
        <button className="line" onClick={() => go('Applications', 'setup')}>
          <Clock3 size={17} />
          <span>Queue blockers</span>
          <small>{work.setup}</small>
        </button>
      )}
      {(networking || work.researching > 0) && (
        <button className="line" onClick={() => go('Networking', 'research')}>
          <Users size={17} />
          <span>
            Contact research
            {networking?.status === 'exhausted' && networking.shortfall > 0 && (
              <small>Search ended {networking.shortfall} below target</small>
            )}
          </span>
          <small>
            {networking ? `${networking.ready} / ${networking.target} ready` : `${work.researching} active`}
          </small>
        </button>
      )}
      <button className="line" onClick={() => go('Settings', 'connections')}>
        <Mail size={17} />
        <span>Gmail monitor</span>
        <small title={'Last success ' + dateLabel(mail.last_success)}>{state}</small>
      </button>
      {work.waiting_dot + work.blocked > 0 && (
        <button className="line" onClick={() => go('Settings', 'runs')}>
          <Clock3 size={17} />
          <span>Task queue</span>
          <small>
            {work.waiting_dot === 50 ? '50+' : work.waiting_dot} for Dot · {work.blocked} blocked
          </small>
        </button>
      )}
    </section>
  )
}

export function Overview() {
  const { inspect } = useApp()
  const { data, error } = useQuery('overview', overview)
  if (!data) return <Loading error={error} />
  return (
    <div className="stack sections">
      <Cards data={data} />
      <div className="overview-grid">
        <Attention data={data} />
        <Progress data={data} />
      </div>
      {data.activity.length > 0 && (
        <details className="panel">
          <summary className="pad">Recent activity</summary>
          {data.activity.map((item) => {
            const { job_id } = item
            const contents = (
              <>
                <i />
                <span>
                  {pretty(item.kind)}
                  {item.company && (
                    <small>
                      {item.company} · {item.title}
                    </small>
                  )}
                </span>
                <time>{dateLabel(item.at)}</time>
              </>
            )
            return job_id ? (
              <button className="line activity" key={item.id} onClick={() => inspect(job_id)}>
                {contents}
              </button>
            ) : (
              <div className="line activity" key={item.id}>
                {contents}
              </div>
            )
          })}
        </details>
      )}
    </div>
  )
}
