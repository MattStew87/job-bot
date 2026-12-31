import { useDeferredValue, useState } from 'react'
import { ArrowRight, CalendarDays, ChevronRight, CircleHelp, FileText, MapPin, Search } from 'lucide-react'
import { z } from 'zod'
import { dateLabel, docSchema, pay, pretty, read, taskReason } from './client'
import {
  Alert,
  Avatar,
  Badge,
  Dialog,
  Empty,
  FileLink,
  Find,
  LinkOut,
  Loading,
  Pager,
  Tabs,
  useAction,
  useApp,
  useQuery,
} from './ui'
import { Questions, Messages, Verification } from './Review'
import { Clarification, Requirement, reviewSchema } from './PostingReview'

const tabs = {
  pipeline: 'Applications',
  interview: 'Interviews',
  clarify: 'Needs review',
  questions: 'Needs answer',
  inbox: 'Inbox',
  saic: 'SAIC',
}
const views: Record<string, string> = {
  pipeline: 'All applications',
  applied: 'Applied',
  interview: 'Interview',
  rejected: 'Rejected',
}
const shortcuts: Record<string, string> = {
  attention: 'Needs review',
  working: 'In progress',
  offer: 'Offer',
  archive: 'Archived',
  verify: 'Awaiting confirmation',
  all: 'All jobs',
  in_progress: 'Active workflows',
  setup: 'Queue blockers',
  review: 'For review',
  held: 'Networking holds',
  needs_answer: 'Needs answer',
  awaiting_confirmation: 'Awaiting confirmation',
  closed: 'Closed or skipped',
  recovery: 'Recovery',
  clarify: tabs.clarify,
  unsuitable: 'Excluded',
  manual: 'Manual only',
  confirmed_today: 'Confirmed today',
  evaluated_today: 'Evaluated today',
  invitations_today: 'Invitations today',
  saic: 'Latest SAIC matches',
}
const text = z.string(),
  num = z.number(),
  maybe = text.nullish()
const summaryFields = {
  title: text,
  company: text,
  location: maybe,
  arrangement: maybe,
  salary_min: num.nullish(),
  salary_max: num.nullish(),
  requisition: maybe,
}
const summary = z.object({
  ...summaryFields,
  job_id: text,
  display_stage: text,
  display_score: num.nullable(),
  decision: text,
  applied_at: num.nullable(),
  display_applied_at: num.nullish(),
  interview_stage: maybe,
  interview_at: maybe,
})
const list = z.object({
  items: z.array(summary),
  total: num,
  employers: z.array(z.object({ id: text, name: text })),
})
const saic = z.object({
  date: maybe,
  status: text,
  qualified: num.optional(),
  evaluated: num.optional(),
  attempt: z
    .object({
      id: text,
      date: text,
      status: z.enum(['queued', 'checking', 'complete', 'failed', 'paused', 'cancelled', 'superseded']),
      reason: maybe,
      retry_at: num.nullish(),
    })
    .nullable(),
})
const saicCheck = z.object({ id: text, created: z.boolean() })
const employerSchedule = z.object({ saic: z.boolean(), saic_time: text, saic_min_score: num })
const pageSize = 30

export function Applications({ section }: { section?: string }) {
  const { go } = useApp()
  const initial =
    section && (Object.hasOwn(views, section) || Object.hasOwn(shortcuts, section)) ? section : 'pipeline'
  const [view, setView] = useState(initial)
  const tab = section === 'inbox_review' ? 'inbox' : section
  const current = tab === 'questions' || tab === 'inbox' ? tab : Object.hasOwn(tabs, view) ? view : 'pipeline'
  return (
    <div className="stack applications">
      <div className="between toolbar">
        <Tabs
          items={tabs}
          current={current}
          choose={(v) => {
            if (section === v) setView(v)
            else go('Applications', v)
          }}
          label="Application views"
        />
      </div>
      {current === 'questions' ? (
        <Questions />
      ) : current === 'inbox' ? (
        <Messages reviewOnly={section === 'inbox_review'} />
      ) : (
        <History view={view} setView={setView} />
      )}
    </div>
  )
}

function EmployerReview() {
  const { data, error } = useQuery('get_saic_review', saic, { limit: 0 })
  const schedule = useQuery('get_schedules', employerSchedule)
  const settings = schedule.data
  const { go, status } = useApp()
  const action = useAction()
  const [request, setRequest] = useState<{ id: string; previous?: string }>()
  const attempt = data?.attempt
  const waitingForCheck = !error && request && attempt?.id !== request.id && attempt?.id === request.previous
  const inFlight = attempt?.status === 'queued' || attempt?.status === 'checking'
  const checkStatus = action.busy
    ? 'Requesting check…'
    : waitingForCheck
      ? 'Check queued'
      : attempt
        ? {
            queued: attempt.retry_at ? 'Retry queued · ' + dateLabel(attempt.retry_at) : 'Check queued',
            checking: 'Checking SAIC…',
            complete: 'Check complete',
            failed: 'Check failed' + (attempt.reason ? ' · ' + attempt.reason : ''),
            paused: 'Check paused',
            cancelled: 'Check cancelled',
            superseded: 'Check superseded',
          }[attempt.status]
        : 'No checks yet'
  return (
    <div className={'notice stack tight' + (settings?.saic ? ' saic-enabled' : '')}>
      <div className="between wrap">
        <div>
          <h3>SAIC · Manual applications only</h3>
          {settings && (
            <p>
              {settings.saic ? 'Daily scan at' : 'Daily scan is off. Saved time'} {settings.saic_time} ET ·
              Minimum score {settings.saic_min_score}/100
            </p>
          )}
          {data?.date && (
            <small>
              Last complete result · {data.date} · {data.evaluated} scanned · {data.qualified} matches
            </small>
          )}
          {(data || action.busy || waitingForCheck) && (
            <p
              role="status"
              className={
                !action.busy && !waitingForCheck && attempt?.status === 'failed'
                  ? 'saic-check-failed'
                  : undefined
              }
            >
              {checkStatus}
            </p>
          )}
        </div>
        <div className="inline">
          <button onClick={() => go('Settings', 'schedules')}>
            Schedule{settings ? (settings.saic ? ' on' : ' off') : ''}
          </button>
          <button
            disabled={action.busy || !!waitingForCheck || inFlight || status.paused || status.restored}
            onClick={() =>
              action.run(async () => {
                const result = await read('check_saic_now', saicCheck)
                setRequest({ id: result.id, previous: attempt?.id })
              })
            }
          >
            Check now
          </button>
        </div>
      </div>
      <Alert error={error || schedule.error || action.error} />
    </div>
  )
}

function History({ view, setView }: { view: string; setView: (choice: string) => void }) {
  const { inspect } = useApp()
  const [search, setSearch] = useState('')
  const [employer, setEmployer] = useState('')
  const [sort, setSort] = useState(view === 'interview' ? 'interview' : view === 'saic' ? 'score' : 'recent')
  const [offset, setOffset] = useState(0)
  const { data, error } = useQuery('list_applications', list, {
    search: useDeferredValue(search),
    employer,
    view,
    sort,
    offset,
    limit: pageSize,
  })
  const interview = view === 'interview'
  return (
    <>
      {view === 'saic' && <EmployerReview />}
      {view === 'clarify' && <p>Open a role to continue, resolve a blocker or skip it.</p>}
      <div className="filters">
        <Find
          label="Search jobs or employers"
          value={search}
          onChange={(v) => {
            setSearch(v)
            setOffset(0)
          }}
        />
        <select
          aria-label="Employer"
          value={employer}
          onChange={(e) => {
            setEmployer(e.target.value)
            setOffset(0)
          }}
        >
          <option value="">All employers</option>
          {data?.employers.map((e) => (
            <option key={e.id} value={e.id}>
              {e.name}
            </option>
          ))}
        </select>
        <select
          aria-label="Status"
          value={view}
          onChange={(e) => {
            setView(e.target.value)
            setOffset(0)
            setSort(
              e.target.value === 'interview' ? 'interview' : e.target.value === 'saic' ? 'score' : 'recent',
            )
          }}
        >
          {shortcuts[view] && <option value={view}>{shortcuts[view]}</option>}
          {Object.entries(views).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
        <select
          aria-label="Sort"
          value={sort}
          onChange={(e) => {
            setSort(e.target.value)
            setOffset(0)
          }}
        >
          <option value="recent">Last updated</option>
          <option value="score">Best match</option>
          <option value="company">Employer A–Z</option>
          <option value="applied">Applied date</option>
          <option value="interview">Interview date</option>
        </select>
      </div>
      <section className="panel table">
        <div className="jobrow headings">
          <span>Role {data && '· ' + data.total.toLocaleString()}</span>
          <span>Match</span>
          <span>{interview ? 'Interview stage' : 'Status'}</span>
          <span>{interview ? 'Interview date' : 'Applied'}</span>
        </div>
        {!data ? (
          <Loading error={error} />
        ) : (
          <>
            {data.items.map((job) => {
              const where = [
                job.location,
                job.arrangement && job.arrangement !== 'unknown' ? pretty(job.arrangement) : '',
                pay(job.salary_min, job.salary_max),
              ].filter(Boolean)
              return (
                <button className="jobrow" key={job.job_id} onClick={() => inspect(job.job_id)}>
                  <span className="person">
                    <Avatar name={job.company} />
                    <span>
                      <strong>{job.title}</strong>
                      <span>
                        {job.company}
                        {job.requisition && ' · ' + job.requisition}
                      </span>
                      {where.length > 0 && <small>{where.join(' · ')}</small>}
                    </span>
                  </span>
                  <span className={'score ' + job.decision}>
                    {job.display_score ?? '—'}
                    {job.display_score != null && <small>/100</small>}
                  </span>
                  <span className="badges">
                    {interview ? (
                      <Badge value={job.interview_stage || 'interview'} />
                    ) : view === 'clarify' ? (
                      <Badge value={job.decision} />
                    ) : (
                      <Badge value={job.display_stage}>
                        {views[job.display_stage] || shortcuts[job.display_stage]}
                      </Badge>
                    )}
                  </span>
                  <span className="job-date">
                    {interview
                      ? dateLabel(job.interview_at)
                      : dateLabel(job.display_applied_at ?? job.applied_at, false)}
                  </span>
                  <ChevronRight size={16} />
                </button>
              )
            })}
            {!data.items.length && (
              <Empty
                icon={interview ? CalendarDays : Search}
                title={interview ? 'No interviews in this view' : 'No matching jobs'}
              >
                <p>
                  {search || employer
                    ? 'Try a different search or filter.'
                    : 'Results will appear here when jobs match this view.'}
                </p>
              </Empty>
            )}
            <Pager offset={offset} size={pageSize} total={data.total} move={setOffset} />
          </>
        )}
      </section>
    </>
  )
}

const response = z.object({ field: text, prompt: text, answer: text })
const detail = z.object({
  review: reviewSchema,
  queue_issue: maybe,
  posting: z.object({
    ...summaryFields,
    url: text,
    apply_url: maybe,
    description: maybe,
    posted_at: maybe,
    manual: z.boolean().optional(),
    trusted_source: z.boolean().optional(),
  }),
  application: z.object({
    job_id: text,
    stage: text,
    hold: maybe,
    blocker: maybe,
    stopped: num,
    review_required: num.optional(),
    applied_at: num.nullable(),
    display_applied_at: num.nullish(),
    interview_stage: maybe,
  }),
  grade: z.object({
    score: num,
    decision: text,
    reasons: z.array(text),
    questions: z.array(text),
    confirmable: z.array(text).default([]),
    model_questions: z.array(text).default([]),
    arrangement_question: text.optional(),
    assessment_pending: z.boolean().optional(),
    fit_warning: z.boolean().optional(),
    preference_review: z.boolean().optional(),
    fit_gaps: z.array(text).default([]),
    fit_accepted: z.boolean().optional(),
  }),
  responses: z.array(response),
  documents: z.array(docSchema),
  attempts: z.array(z.object({ state: text, answers: z.array(response) })),
  workflow: z.array(z.object({ state: text, reason: text })),
  timeline: z.array(z.object({ at: num, label: text, detail: text })).optional(),
  origin: z.object({ job_id: text, title: text, applied_at: num }).nullish(),
  mail_pending: z.boolean().optional(),
  message_count: num,
})
type Detail = z.infer<typeof detail>

export function JobDrawer({ id, close }: { id: string; close: () => void }) {
  const { data, error } = useQuery('application_detail', detail, { job_id: id })
  const [tab, setTab] = useState('details')
  const job = data?.posting
  const app = data?.application
  const saved =
    app &&
    (app.display_applied_at ||
      app.applied_at ||
      ['applied', 'interview', 'rejected', 'offer'].includes(app.stage))
  return (
    <Dialog title="Application details" drawer close={close}>
      {!data || !job || !app ? (
        <Loading error={error} />
      ) : (
        <div className="stack">
          <div className="stack tight">
            <div className="person hero">
              <Avatar name={job.company} />
              <div>
                <h2>{job.title}</h2>
                <p>
                  {job.company}
                  {job.requisition && ' · ' + job.requisition}
                </p>
              </div>
            </div>
            <div className="inline wrap">
              <Badge
                value={
                  data.queue_issue && app.stage === 'ready'
                    ? 'blocked'
                    : app.stage === 'awaiting_confirmation' && app.display_applied_at
                      ? 'applied'
                      : app.stage
                }
              />
              {!saved && job.manual && <Badge value="manual">Manual only</Badge>}
              <small>
                {job.location && (
                  <>
                    <MapPin size={13} /> {job.location}{' '}
                  </>
                )}
                {job.arrangement && job.arrangement !== 'unknown' && pretty(job.arrangement)}
              </small>
              {pay(job.salary_min, job.salary_max) && <small>{pay(job.salary_min, job.salary_max)}</small>}
            </div>
            <div className="inline wrap">
              <LinkOut url={job.url}>Original posting</LinkOut>
              {job.apply_url && job.apply_url !== job.url && (
                <LinkOut url={job.apply_url}>Employer application</LinkOut>
              )}
            </div>
          </div>
          <Tabs
            items={{
              details: 'Details',
              answers: 'Answers',
              messages: 'Messages (' + data.message_count + ')',
              history: 'History',
            }}
            current={tab}
            choose={setTab}
            label="Job details"
          />
          {tab === 'details' &&
            (saved ? (
              <SavedDetail data={data} />
            ) : (
              <MainDetail data={data} showMail={() => setTab('messages')} />
            ))}
          {tab === 'answers' && <Submitted data={data} />}
          {tab === 'messages' && <Messages jobId={id} />}
          {tab === 'history' && <Timeline data={data} />}
        </div>
      )}
    </Dialog>
  )
}

function SavedDetail({ data }: { data: Detail }) {
  const { application: app, posting: job, origin } = data
  const applied = app.display_applied_at ?? app.applied_at
  return (
    <div className="stack">
      <dl className="application-facts">
        {applied && (
          <div>
            <dt>Applied</dt>
            <dd>{dateLabel(applied, false)}</dd>
          </div>
        )}
        {origin && (
          <div>
            <dt>Original application</dt>
            <dd>{origin.title}</dd>
          </div>
        )}
        {app.stage === 'interview' && (
          <div>
            <dt>Interview status</dt>
            <dd>{pretty(app.interview_stage || 'needs_scheduling')}</dd>
          </div>
        )}
      </dl>
      {job.description && (
        <details>
          <summary>Job description</summary>
          <p className="prose">{job.description}</p>
        </details>
      )}
    </div>
  )
}

type Approval = {
  kind: 'warning' | 'trust'
  title: string
  company: string
  revision: string
  destination: string
  score: number
  preference: boolean
  preferenceReason?: string
  trust: boolean
  guided: boolean
}

function ConfirmApplication({
  approval,
  data,
  close,
}: {
  approval: Approval
  data: Detail
  close: () => void
}) {
  const { status } = useApp()
  const action = useAction()
  const { kind, title, company, destination, score, preference, preferenceReason, trust, guided, revision } =
    approval
  const warning = kind === 'warning'
  const changed = revision !== data.review.revision
  return (
    <section className="panel pad stack application-confirmation" aria-label="Confirm application">
      <h3>{warning ? 'Continue with this application?' : 'Review this opening?'}</h3>
      <div>
        <h3>{title}</h3>
        <p>{company}</p>
      </div>
      <dl className="application-facts">
        <div>
          <dt>Destination</dt>
          <dd>{destination}</dd>
        </div>
        {warning && (
          <div>
            <dt>Match</dt>
            <dd>{score}/100</dd>
          </div>
        )}
      </dl>
      {warning ? (
        <>
          <p>Queue a live application and accept a fit score exception for this job only.</p>
          {preference && (
            <p>
              <strong>Preference exception</strong>
              {preferenceReason && ' · ' + preferenceReason}
            </p>
          )}
          {trust && <p>Trust this opening and its application destination.</p>}
          <p>Continuing confirms no new skills or experience.</p>
        </>
      ) : (
        <p>
          Trust this opening{guided ? '.' : ' and queue the application.'}{' '}
          {status.permissions.applications
            ? 'Eligible applications may proceed automatically.'
            : 'Live applications are off.'}
        </p>
      )}
      {changed && <p className="notice">The opening changed. Cancel and review the latest details.</p>}
      <Alert error={action.error} />
      <div className="actions">
        <button disabled={action.busy} onClick={close}>
          Cancel
        </button>
        <button
          className="primary"
          disabled={action.busy || changed || (warning && !status.permissions.applications)}
          onClick={async () => {
            const queued = warning
              ? await action.submit(
                  'continue_with_warning',
                  {
                    job_id: data.application.job_id,
                    revision,
                    destination,
                    trust_opening: trust,
                    accept_preference: preference,
                  },
                  'Application queued',
                )
              : await action.submit(
                  'prepare_application',
                  { job_id: data.application.job_id, revision },
                  'Opening reviewed',
                )
            if (queued) close()
          }}
        >
          {warning ? 'Queue live application' : guided ? 'Trust opening' : 'Trust and queue'}
        </button>
      </div>
    </section>
  )
}

function MainDetail({ data, showMail }: { data: Detail; showMail: () => void }) {
  const { application: a, posting: job, grade, review } = data
  const { go, status } = useApp()
  const action = useAction()
  const [reason, setReason] = useState('')
  const [approval, setApproval] = useState<Approval>()
  const [retrying, setRetrying] = useState(false)
  const job_id = a.job_id
  const work = data.workflow.at(-1)
  const pending = data.attempts.some((item) => ['reserved', 'uncertain'].includes(item.state))
  const unsubmitted = !a.applied_at && !a.stopped
  if (pending) {
    return (
      <>
        <p className="notice">Waiting for confirmation. Job Bot will not apply again.</p>
        <Verification jobId={job_id} />
      </>
    )
  }
  const warning =
    grade.fit_warning && !grade.fit_accepted && unsubmitted && a.stage === 'review' && review.editable
  const needsTrust = !job.trusted_source || !!a.review_required
  const gaps = [...new Set([...grade.model_questions, ...grade.fit_gaps])].filter(
    (gap) => !grade.preference_review || gap !== grade.reasons[0],
  )
  function confirm(kind: Approval['kind']) {
    setApproval({
      kind,
      title: job.title,
      company: job.company,
      revision: review.revision,
      destination: new URL(job.apply_url || job.url).hostname,
      score: grade.score,
      preference: !!grade.preference_review,
      preferenceReason: grade.preference_review ? grade.reasons[0] : undefined,
      trust: needsTrust,
      guided: status.guided,
    })
  }
  const retry = unsubmitted && (work?.state === 'blocked' || a.stage === 'verification')
  const assessment = review.assessment
  const assessAgain =
    !assessment ||
    ['failed', 'done', 'cancelled'].includes(assessment.state) ||
    assessment.control === 'cancelled'
  const skip = (
    <button
      className="danger"
      disabled={action.busy}
      onClick={() => action.submit('skip_job', { job_id, revision: review.revision }, 'Job skipped')}
    >
      Skip job
    </button>
  )
  if (data.mail_pending && unsubmitted && a.stage === 'review') {
    return (
      <div className="notice stack tight">
        <p>A linked message needs review before Job Bot can apply.</p>
        <div className="inline wrap">
          <button onClick={showMail}>Review message</button>
          {skip}
        </div>
      </div>
    )
  }
  return (
    <>
      <dl className="application-facts">
        <div>
          <dt>Match</dt>
          <dd>
            {grade.score}/100
            {grade.fit_accepted && ' · Warning accepted'}
          </dd>
        </div>
      </dl>
      {a.hold && a.stage === 'held' && (
        <div className="notice stack tight">
          <h3>Networking hold</h3>
          <p>{a.hold}</p>
          <div className="inline wrap">
            <button onClick={() => go('Networking', 'research')}>Open research</button>
            <button
              className="primary"
              disabled={action.busy}
              onClick={() => action.submit('release_hold', { job_id }, 'Hold released')}
            >
              Release hold
            </button>
          </div>
        </div>
      )}
      {a.stage === 'needs_answer' && (
        <button className="primary" onClick={() => go('Applications', 'questions')}>
          <CircleHelp size={16} />
          Review questions
        </button>
      )}
      {!data.queue_issue &&
        (a.blocker || work?.reason) &&
        (work?.state === 'blocked' || ['verification', 'recovery'].includes(a.stage)) && (
          <p className="notice">{a.blocker || work?.reason}</p>
        )}
      {data.queue_issue && (
        <div className="notice stack tight">
          <h3>Queue blocker</h3>
          <p>{data.queue_issue}</p>
          <div className="inline wrap">
            <button onClick={() => go('Settings', 'preferences')}>Job preferences</button>
            <button onClick={() => go('Settings', 'permissions')}>Permissions</button>
          </div>
        </div>
      )}
      {a.stage === 'verification' && <Verification jobId={job_id} />}
      {retry && (
        <button disabled={action.busy} onClick={() => setRetrying(true)}>
          Retry application
        </button>
      )}
      {retry && retrying && (
        <Dialog title="Retry this application?" close={() => setRetrying(false)}>
          <div className="stack">
            <strong>
              {job.title} · {job.company}
            </strong>
            <p>
              Check the employer portal and your inbox first. Only retry if the previous browser has stopped
              and the application wasn’t submitted. The new attempt may start immediately.
            </p>
            <Alert error={action.error} />
            <div className="inline wrap actions">
              <button onClick={() => setRetrying(false)} disabled={action.busy}>
                Cancel
              </button>
              <button
                className="primary"
                disabled={action.busy}
                onClick={async () => {
                  if (
                    await action.submit(
                      'retry_application',
                      { job_id, previous_browser_stopped: true },
                      'Retry queued',
                    )
                  )
                    setRetrying(false)
                }}
              >
                I checked, retry
              </button>
            </div>
          </div>
        </Dialog>
      )}
      {unsubmitted && a.stage === 'ready' && (
        <details>
          <summary>Hold for networking</summary>
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault()
              void action.submit('hold_application', { job_id, reason }, 'Application held')
            }}
          >
            <label>
              Reason for the hold
              <textarea required value={reason} onChange={(e) => setReason(e.target.value)} maxLength={500} />
            </label>
            <button disabled={action.busy}>Hold and start research</button>
          </form>
        </details>
      )}
      {approval?.kind === 'trust' && (
        <ConfirmApplication approval={approval} data={data} close={() => setApproval(undefined)} />
      )}
      {unsubmitted && a.stage === 'review' && !warning && !approval && (
        <div className="inline wrap">
          {!job.manual &&
            !grade.assessment_pending &&
            grade.decision === 'eligible' &&
            (!status.guided || needsTrust) && (
              <button className="primary" disabled={action.busy} onClick={() => confirm('trust')}>
                {status.guided ? 'Trust opening' : 'Trust and queue'}
              </button>
            )}
          {skip}
        </div>
      )}
      <Alert error={action.error} />
      <div className="stack tight">
        {warning && (
          <div className="notice stack tight">
            <h3>{grade.preference_review ? 'Check your preferences' : 'Fit warning'}</h3>
            {grade.preference_review && <p>{grade.reasons[0]}</p>}
            {gaps.length > 0 && (
              <p>
                <strong>Unverified</strong> · {gaps.join(' · ')}
              </p>
            )}
            {!status.permissions.applications && <p>Live applications are off.</p>}
            {approval?.kind === 'warning' ? (
              <ConfirmApplication approval={approval} data={data} close={() => setApproval(undefined)} />
            ) : (
              <div className="inline wrap">
                <button
                  className="primary"
                  disabled={action.busy || !status.permissions.applications}
                  onClick={() => confirm('warning')}
                >
                  Continue
                </button>
                {skip}
              </div>
            )}
          </div>
        )}
        {!grade.fit_warning && <h3>Qualification</h3>}
        {grade.assessment_pending && (
          <div className="notice stack tight">
            <p>
              {a.stage === 'held'
                ? 'Updated facts will be assessed after the hold is released.'
                : assessAgain
                  ? 'The updated facts need a signed-in assessment.'
                  : 'Waiting for Codex to review this opening.'}
            </p>
            {assessment?.reason && <p>{taskReason(assessment.reason)}</p>}
            {review.editable && !review.check_browser && a.stage !== 'held' && assessAgain && (
              <button
                disabled={action.busy}
                onClick={() =>
                  action.submit('reassess_job', { job_id, revision: review.revision }, 'Assessment requested')
                }
              >
                Review updated facts
              </button>
            )}
            {assessment?.state === 'waiting_person' && (
              <button
                disabled={action.busy}
                onClick={() =>
                  action.submit(
                    'retry_assessment',
                    { run_id: assessment.run_id },
                    'Assessment retry requested',
                  )
                }
              >
                Retry assessment
              </button>
            )}
          </div>
        )}
        {!grade.fit_warning && !grade.assessment_pending && (
          <ul>
            {grade.reasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        )}
        {!grade.fit_warning && !grade.assessment_pending && !!grade.questions.length && (
          <>
            <h3>Open questions</h3>
            {Object.keys(review.clarifications).length > 0 && (
              <p>
                Some requirements are still unresolved. Update the relevant saved facts or skip this opening.
              </p>
            )}
            <ul>
              {grade.questions.map((q) => (
                <li key={q}>
                  {q}
                  {review.editable && grade.arrangement_question === q && !review.check_browser && (
                    <form
                      className="stack tight"
                      onSubmit={(e) => {
                        e.preventDefault()
                        const arrangement = new FormData(e.currentTarget).get('arrangement')
                        void action.submit(
                          'correct_posting',
                          {
                            job_id,
                            revision: review.revision,
                            same_opening: true,
                            changes: { arrangement },
                          },
                          'Work arrangement saved',
                        )
                      }}
                    >
                      <label>
                        Verified on the original posting
                        <select name="arrangement" required defaultValue="">
                          <option value="" disabled>
                            Choose arrangement
                          </option>
                          <option value="remote">Remote</option>
                          <option value="hybrid">Hybrid</option>
                          <option value="onsite">Onsite</option>
                        </select>
                      </label>
                      <button disabled={action.busy}>Confirm arrangement</button>
                    </form>
                  )}
                  {review.editable && !grade.arrangement_question && grade.confirmable.includes(q) && (
                    <Requirement key={review.revision} jobId={job_id} review={review} question={q} />
                  )}
                  {review.editable && !grade.arrangement_question && grade.model_questions.includes(q) && (
                    <Clarification key={review.revision} jobId={job_id} review={review} question={q} />
                  )}
                </li>
              ))}
            </ul>
            {!grade.arrangement_question &&
              grade.questions.some(
                (q) => !grade.confirmable.includes(q) && !grade.model_questions.includes(q),
              ) && (
                <>
                  <button className="text" onClick={() => go('Settings', 'profile')}>
                    Check your profile <ArrowRight size={14} />
                  </button>
                  <button className="text" onClick={() => go('Settings', 'preferences')}>
                    Check job preferences <ArrowRight size={14} />
                  </button>
                </>
              )}
          </>
        )}
        {Object.keys(review.evidence).map((q) => (
          <Requirement key={review.revision + q} jobId={job_id} review={review} question={q} />
        ))}
        {Object.keys(review.clarifications)
          .filter(
            (q) =>
              !grade.model_questions.includes(q) ||
              !review.editable ||
              !status.guided ||
              job.manual ||
              grade.confirmable.includes(q),
          )
          .map((q) => (
            <Clarification key={review.revision + q} jobId={job_id} review={review} question={q} />
          ))}
      </div>
      <section className="stack tight">
        <div className="between">
          <h3>Job description</h3>
          <small>{job.posted_at}</small>
        </div>
        <p className="prose">
          {job.description || 'No description was captured. Review the original listing.'}
        </p>
      </section>
      {unsubmitted && a.stage !== 'closed' && a.stage !== 'review' && <div className="actions">{skip}</div>}
    </>
  )
}

function Submitted({ data }: { data: Detail }) {
  const answers = data.attempts.find((t) => t.state !== 'disproved')?.answers || data.responses
  return (
    <div className="stack">
      <h3>Documents</h3>
      {data.documents.map((doc) => (
        <FileLink key={doc.id} id={doc.id} name={doc.name} />
      ))}
      {!data.documents.length && <p>No document linked in Job Bot.</p>}
      <h3>Answers</h3>
      {answers.map((a) => (
        <div className="inset" key={a.field}>
          <strong>{a.prompt}</strong>
          <p className="prose">{a.answer}</p>
        </div>
      ))}
      {!answers.length && <Empty title="No captured answers" icon={FileText} />}
    </div>
  )
}

function Timeline({ data }: { data: Detail }) {
  if (!data.timeline?.length) return <Empty title="No history yet" />
  return (
    <ol className="application-timeline">
      {data.timeline.map((entry, i) => (
        <li key={i}>
          <div>
            <strong>{entry.label}</strong>
            {entry.detail && <p>{entry.detail}</p>}
          </div>
          <time>{dateLabel(entry.at)}</time>
        </li>
      ))}
    </ol>
  )
}
