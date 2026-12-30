import { useDeferredValue, useState } from 'react'
import {
  ArrowRight,
  CalendarDays,
  ChevronRight,
  CircleHelp,
  Clock3,
  FileText,
  MapPin,
  Plus,
  Search,
} from 'lucide-react'
import { z } from 'zod'
import { dateLabel, docSchema, pay, pretty, read } from './client'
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
  verify: 'Submissions to verify',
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
  stage: text,
  display_stage: text,
  score: num,
  imported: num.nullish(),
  career_desk_score: num.nullish(),
  decision: text,
  applied_at: num.nullable(),
  legacy_applied_at: num.nullish(),
  updated: num,
  interview_stage: maybe,
  interview_at: maybe,
  manual: num,
  work: maybe,
  control: maybe,
  queue_issue: maybe,
})
const list = z.object({
  items: z.array(summary),
  total: num,
  employers: z.array(z.object({ id: text, name: text })),
})
const imported = z.object({ job_id: text, created: z.boolean() })
const saic = z.object({ date: maybe, status: text, qualified: num.optional(), evaluated: num.optional() })
const employerSchedule = z.object({ saic: z.boolean(), saic_time: text, saic_min_score: num })
const pageSize = 30

function AddJob({ close }: { close: () => void }) {
  const { inspect } = useApp()
  const [manual, setManual] = useState(false)
  const action = useAction()
  return (
    <Dialog title="Add an opening" close={close}>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          const job = Object.fromEntries(new FormData(e.currentTarget))
          void action.run(async () => {
            const result = manual
              ? await read('import_job', imported, { job })
              : await read('import_url', imported, job)
            close()
            inspect(result.job_id)
          })
        }}
      >
        <p>Save a specific opening for review. Adding a link won’t submit an application.</p>
        <label>
          Posting URL
          <input type="url" name="url" placeholder="https://" required />
        </label>
        <label>
          Employer{!manual && ' (if missing from the listing)'}
          <input name="company" required={manual} />
        </label>
        <label className="check">
          <input type="checkbox" checked={manual} onChange={(e) => setManual(e.target.checked)} />
          Enter posting details myself
        </label>
        {manual && (
          <>
            <label>
              Title
              <input name="title" required />
            </label>
            <label>
              Location
              <input name="location" />
            </label>
            <label>
              Description
              <textarea rows={6} name="description" required />
            </label>
          </>
        )}
        <Alert error={action.error} />
        <div className="actions">
          <button type="button" onClick={close}>
            Cancel
          </button>
          <button className="primary" disabled={action.busy}>
            {action.busy ? 'Reading…' : 'Add for review'}
          </button>
        </div>
      </form>
    </Dialog>
  )
}

export function Applications({ section }: { section?: string }) {
  const { go } = useApp()
  const [add, setAdd] = useState(false)
  const initial =
    section && (Object.hasOwn(views, section) || Object.hasOwn(shortcuts, section)) ? section : 'pipeline'
  const [view, setView] = useState(initial)
  const tab = section === 'inbox_review' ? 'inbox' : section
  const current = tab === 'questions' || tab === 'inbox' ? tab : Object.hasOwn(tabs, view) ? view : 'pipeline'
  return (
    <div className="stack">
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
        <button className="primary" onClick={() => setAdd(true)}>
          <Plus size={16} />
          Add job
        </button>
      </div>
      {current === 'questions' ? (
        <Questions />
      ) : current === 'inbox' ? (
        <Messages reviewOnly={section === 'inbox_review'} />
      ) : (
        <History view={view} setView={setView} />
      )}
      {add && <AddJob close={() => setAdd(false)} />}
    </div>
  )
}

function EmployerReview() {
  const { data, error } = useQuery('get_saic_review', saic, { limit: 0 })
  const schedule = useQuery('get_schedules', employerSchedule)
  const settings = schedule.data
  const { go, status } = useApp()
  const action = useAction()
  return (
    <div className="notice stack tight">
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
              {data.date} · {data.evaluated} scanned · {data.qualified} matches
            </small>
          )}
        </div>
        <div className="inline">
          <button onClick={() => go('Settings', 'schedules')}>Schedule</button>
          {settings?.saic && (
            <button
              disabled={action.busy || status.paused}
              onClick={() => action.submit('start_saic_review', {}, 'Today’s scan requested')}
            >
              Check today
            </button>
          )}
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
      {view === 'clarify' && (
        <p>
          These jobs have unconfirmed requirements. Open a role to see what’s missing before it can qualify.
        </p>
      )}
      <div className="filters">
        <Find
          label="Search jobs, employers or IDs"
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
                  {job.imported ? (
                    <span className="score" title="Career Desk score">
                      {job.career_desk_score ?? '—'}
                    </span>
                  ) : (
                    <span className={'score ' + job.decision}>
                      {job.score}
                      <small>/100</small>
                    </span>
                  )}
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
                      : dateLabel(job.applied_at ?? job.legacy_applied_at, false)}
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
                    : 'Results will appear here after a search or import.'}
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

const response = z.object({ field: text, prompt: text, answer: text, evidence: text })
const moment = z.object({ at: num, kind: text })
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
    source: maybe,
  }),
  application: z.object({
    job_id: text,
    stage: text,
    strategy: text,
    hold: maybe,
    blocker: maybe,
    stopped: num,
    review_required: num.optional(),
    applied_at: num.nullable(),
    legacy_applied_at: num.nullish(),
    attempted_at: num.nullable(),
    interview_stage: maybe,
    interview_at: maybe,
  }),
  grade: z.object({
    score: num,
    imported: z.boolean().optional(),
    career_desk_score: num.nullish(),
    decision: text,
    reasons: z.array(text),
    questions: z.array(text),
    confirmable: z.array(text).default([]),
    model_questions: z.array(text).default([]),
    arrangement_question: text.optional(),
    assessment_pending: z.boolean().optional(),
  }),
  responses: z.array(response),
  documents: z.array(docSchema),
  attempts: z.array(
    z.object({ id: text, state: text, dispatched: num.nullable(), created: num, answers: z.array(response) }),
  ),
  workflow: z.array(z.object({ state: text, reason: text, at: num })),
  events: z.array(moment),
  outcomes: z.array(moment.extend({ active: num, interview_stage: maybe, interview_at: maybe })),
  proofs: z.array(moment.extend({ ref: text, detail: z.record(text, z.unknown()) })),
  message_count: num,
})
type Detail = z.infer<typeof detail>
type Application = Detail['application']

export function JobDrawer({ id, close }: { id: string; close: () => void }) {
  const { data, error } = useQuery('application_detail', detail, { job_id: id })
  const [tab, setTab] = useState('details')
  const job = data?.posting
  return (
    <Dialog title="Application details" drawer close={close}>
      {!data || !job ? (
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
              {data.application.legacy_applied_at ? (
                <Badge value="applied">Applied · Career Desk</Badge>
              ) : (
                <Badge
                  value={
                    data.queue_issue && data.application.stage === 'ready'
                      ? 'blocked'
                      : data.application.stage
                  }
                />
              )}
              {job.manual && <Badge value="manual">Manual only</Badge>}
              <small>
                {job.location && (
                  <>
                    <MapPin size={13} /> {job.location}{' '}
                  </>
                )}
                {job.arrangement && pretty(job.arrangement)}
              </small>
              {pay(job.salary_min, job.salary_max) && <small>{pay(job.salary_min, job.salary_max)}</small>}
            </div>
            <div className="inline wrap">
              <LinkOut url={job.url}>Original posting</LinkOut>
              {job.apply_url && job.apply_url !== job.url && (
                <LinkOut url={job.apply_url}>Employer application</LinkOut>
              )}
              {job.source && <small>{pretty(job.source)}</small>}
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
          {tab === 'details' && <MainDetail data={data} />}
          {tab === 'answers' && <Submitted data={data} />}
          {tab === 'messages' && <Messages jobId={id} />}
          {tab === 'history' && <Timeline data={data} />}
        </div>
      )}
    </Dialog>
  )
}

function MainDetail({ data }: { data: Detail }) {
  const { application: a, posting: job, grade, review } = data
  const { go, status } = useApp()
  const action = useAction()
  const [reason, setReason] = useState('')
  const job_id = a.job_id
  const work = data.workflow.at(-1)
  const pending = data.attempts.some((item) => ['reserved', 'uncertain'].includes(item.state))
  const unsubmitted = !a.applied_at && !pending && !a.stopped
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
      onClick={() => {
        if (window.confirm('Stop work and skip this opening? Its history will remain.'))
          void action.submit('skip_job', { job_id }, 'Job skipped')
      }}
    >
      Skip job
    </button>
  )
  return (
    <>
      <div className="facts">
        <div>
          <small>{a.legacy_applied_at ? 'Applied per Career Desk' : 'Applied'}</small>
          <strong>{dateLabel(a.applied_at ?? a.legacy_applied_at)}</strong>
        </div>
        <div>
          <small>Strategy</small>
          <strong>{a.strategy === 'dot' ? 'Dot' : pretty(a.strategy)}</strong>
        </div>
        <div>
          <small>Match</small>
          {grade.imported ? (
            <strong>
              {grade.career_desk_score == null
                ? 'Not scored'
                : grade.career_desk_score + '/100 · Career Desk'}
            </strong>
          ) : (
            <strong>
              {grade.score}/100 · {pretty(grade.decision)}
            </strong>
          )}
        </div>
      </div>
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
      {(a.blocker || work?.reason) && <p className="notice">{a.blocker || work?.reason}</p>}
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
      {(a.stage === 'verification' || pending) && <Verification jobId={job_id} />}
      {retry && (
        <button
          disabled={action.busy}
          onClick={() => {
            if (
              window.confirm(
                'Has the previous browser stopped? Check the employer portal and inbox first. A retry may start immediately.',
              )
            )
              void action.submit(
                'retry_application',
                { job_id, previous_browser_stopped: true },
                'Retry queued',
              )
          }}
        >
          Retry after checking the previous session
        </button>
      )}
      {a.stage === 'interview' && <Interview key={a.interview_stage + '-' + a.interview_at} app={a} />}
      {(a.applied_at || a.attempted_at) && <Outcome key={a.stage} app={a} />}
      {!a.applied_at && pending && <Reconcile jobId={job_id} />}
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
      {unsubmitted && a.stage === 'review' && (
        <div className="inline wrap">
          {!job.manual &&
            grade.decision === 'eligible' &&
            (!status.guided || !job.trusted_source || !!a.review_required) && (
              <button
                className="primary"
                disabled={action.busy}
                onClick={() => {
                  if (
                    window.confirm(
                      (status.guided
                        ? 'Trust this opening? Eligible jobs may proceed automatically. '
                        : 'Trust this opening and queue it? ') +
                        (status.permissions.applications
                          ? 'Live applications are enabled.'
                          : 'Live applications are off.'),
                    )
                  )
                    void action.submit(
                      'prepare_application',
                      { job_id, revision: review.revision },
                      'Opening reviewed',
                    )
                }}
              >
                {status.guided ? 'Trust opening' : 'Trust and queue'}
              </button>
            )}
          {skip}
        </div>
      )}
      <Alert error={action.error} />
      <div className="stack tight">
        <h3>Qualification</h3>
        {grade.assessment_pending && (
          <div className="notice stack tight">
            <p>
              {a.stage === 'held'
                ? 'Updated facts will be assessed after the hold is released.'
                : assessAgain
                  ? 'The updated facts need a signed-in assessment.'
                  : 'Waiting for Codex to assess the updated facts.'}
            </p>
            {assessment?.reason && <p>{assessment.reason}</p>}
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
        <ul>
          {grade.reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
        {!!grade.questions.length && (
          <>
            <h3>Open questions</h3>
            {!grade.assessment_pending && Object.keys(review.clarifications).length > 0 && (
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

function localInput(iso?: string | null) {
  if (!iso) return ''
  const date = new Date(iso)
  return new Date(+date - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}

function Interview({ app }: { app: Application }) {
  const [stage, setStage] = useState(app.interview_stage || 'needs_scheduling')
  const [date, setDate] = useState(localInput(app.interview_at))
  const action = useAction()
  return (
    <form
      className="stack inset"
      onSubmit={(e) => {
        e.preventDefault()
        void action.submit(
          'set_interview',
          { job_id: app.job_id, stage, interview_at: date ? new Date(date).toISOString() : null },
          'Interview saved',
        )
      }}
    >
      <div className="between wrap">
        <h3>Interview</h3>
        <Badge value={app.interview_stage || 'needs_scheduling'} />
      </div>
      <div className="form-grid">
        <label>
          Interview stage
          <select value={stage} onChange={(e) => setStage(e.target.value)}>
            <option value="needs_scheduling">Needs scheduling</option>
            <option value="scheduled">Scheduled</option>
            <option value="awaiting_outcome">Awaiting outcome</option>
          </select>
        </label>
        <label>
          Local date and time
          <input
            type="datetime-local"
            required={stage === 'scheduled'}
            value={date}
            onChange={(e) => setDate(e.target.value)}
          />
        </label>
      </div>
      <Alert error={action.error} />
      <button className="primary" disabled={action.busy}>
        Save interview
      </button>
    </form>
  )
}

function Outcome({ app }: { app: Application }) {
  const action = useAction()
  const [value, setValue] = useState(app.stage)
  return (
    <details>
      <summary>Correct application status</summary>
      <div className="stack">
        <label>
          Application status
          <select value={value} onChange={(e) => setValue(e.target.value)}>
            {!app.applied_at && (
              <option disabled value={app.stage}>
                {pretty(app.stage)}
              </option>
            )}
            {['applied', 'interview', 'offer', 'rejected', 'closed']
              .filter((x) => x !== 'applied' || app.applied_at)
              .map((x) => (
                <option key={x} value={x}>
                  {pretty(x)}
                </option>
              ))}
          </select>
        </label>
        <Alert error={action.error} />
        <button
          disabled={action.busy || value === app.stage}
          onClick={() => action.submit('set_outcome', { job_id: app.job_id, stage: value }, 'Status saved')}
        >
          Save status
        </button>
      </div>
    </details>
  )
}

function Reconcile({ jobId }: { jobId: string }) {
  const [outcome, setOutcome] = useState('')
  const [evidence, setEvidence] = useState('')
  const action = useAction()
  return (
    <details open>
      <summary>Verify the earlier attempt</summary>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          if (
            outcome === 'not_submitted' &&
            !window.confirm(
              'Positive confirmation of non-submission is required. Releasing this attempt may queue another submission. Continue?',
            )
          )
            return
          void action.submit(
            'resolve_submission',
            { job_id: jobId, outcome, evidence, previous_browser_stopped: true },
            'Evidence recorded',
          )
        }}
      >
        <p>
          Check the employer portal and your inbox. An application may have gone through even if you never
          received a confirmation.
        </p>
        <label>
          Verified result
          <select required value={outcome} onChange={(e) => setOutcome(e.target.value)}>
            <option value="">Choose a result</option>
            <option value="confirmed">Employer received the application</option>
            <option value="not_submitted">Employer confirmed no submission</option>
          </select>
        </label>
        <label>
          Evidence or confirmation number
          <textarea
            minLength={10}
            maxLength={1500}
            required
            value={evidence}
            onChange={(e) => setEvidence(e.target.value)}
          />
        </label>
        <label className="check">
          <input type="checkbox" required />
          The earlier browser session has stopped
        </label>
        <Alert error={action.error} />
        <button disabled={action.busy}>Record evidence</button>
      </form>
    </details>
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
      <h3>{data.attempts.length ? 'Answers at reservation' : 'Prepared answers'}</h3>
      {answers.map((a) => (
        <div className="inset" key={a.field}>
          <strong>{a.prompt}</strong>
          <p className="prose">{a.answer}</p>
          <small>Source · {pretty(a.evidence.split(':')[0])}</small>
        </div>
      ))}
      {!answers.length && <Empty title="No captured answers" icon={FileText} />}
    </div>
  )
}

function Timeline({ data }: { data: Detail }) {
  return (
    <div className="stack">
      {data.review.changes.length > 0 && (
        <section>
          <h3>Posting corrections</h3>
          {data.review.changes.map((change, i) => (
            <p key={i}>
              {dateLabel(change.created)} · {change.fields.map(pretty).join(', ')}
            </p>
          ))}
        </section>
      )}
      <h3>Submission evidence</h3>
      {!data.proofs.length && <p>No application confirmation yet.</p>}
      {data.proofs.map((proof) => (
        <div className="inset" key={proof.kind + proof.ref}>
          <div className="between">
            <Badge value={proof.kind} />
            <small>{dateLabel(proof.at)}</small>
          </div>
          {Object.entries(proof.detail).map(([key, value]) => (
            <p key={key}>
              {pretty(key)} · {typeof value === 'object' ? JSON.stringify(value) : String(value)}
            </p>
          ))}
          <small>Reference · {proof.ref}</small>
        </div>
      ))}
      {data.attempts.map((a) => (
        <details key={a.id}>
          <summary>
            Attempt · {pretty(a.state)} · {dateLabel(a.dispatched || a.created)}
          </summary>
          <div className="stack">
            {a.answers.map((answer) => (
              <div key={answer.field}>
                <strong>{answer.prompt}</strong>
                <p>{answer.answer}</p>
              </div>
            ))}
          </div>
        </details>
      ))}
      {!!data.outcomes.length && (
        <section>
          <h3>Outcomes</h3>
          {data.outcomes.map((entry, i) => (
            <div key={i} className="between row">
              <span>
                {pretty(entry.interview_stage || entry.kind)}
                {!entry.active && ' · Corrected'}
              </span>
              <time>{dateLabel(entry.interview_at || entry.at)}</time>
            </div>
          ))}
        </section>
      )}
      {!!data.workflow.length && (
        <section>
          <h3>Workflow</h3>
          {data.workflow
            .slice()
            .reverse()
            .map((event, i) => (
              <div className="line" key={i}>
                <Clock3 size={15} />
                <span>
                  {pretty(event.state)}
                  {event.reason && <small>{event.reason}</small>}
                </span>
                <time>{dateLabel(event.at)}</time>
              </div>
            ))}
        </section>
      )}
      <section>
        <h3>Activity</h3>
        {data.events.map((event, i) => (
          <div key={i} className="between row">
            <span>{pretty(event.kind)}</span>
            <time>{dateLabel(event.at)}</time>
          </div>
        ))}
      </section>
    </div>
  )
}
