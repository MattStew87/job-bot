import { useState } from 'react'
import { Archive, CalendarClock } from 'lucide-react'
import { z } from 'zod'
import { dateLabel, pretty, read, taskReason } from './client'
import { Alert, Badge, Dialog, Empty, Loading, Pager, Tabs, useAction, useApp, useQuery } from './ui'
import { Form, NumberInput, field } from './Profile'

const text = z.string(),
  num = z.number(),
  nullable = num.nullable()
const rates = z.object({
  model: text,
  input_microusd_per_million: num,
  output_microusd_per_million: num,
  cached_microusd_per_million: nullable,
  cache_write_microusd_per_million: nullable,
  daily_budget_microusd: num,
})
const modelSettings = z.object({
  configuration: z.record(text, rates),
  permitted: z.boolean(),
  credential_saved: z.boolean(),
})
const costs = z.object({
  summary: z.array(
    z.object({
      purpose: text,
      provider: text,
      attempts: num,
      input_tokens: nullable,
      output_tokens: nullable,
      estimated_microusd: nullable,
      pending_attempts: num,
      missing_usage_attempts: num,
      unknown_price_attempts: num,
      unpriced_reserved_microusd: nullable,
    }),
  ),
})
const snapshot = z.object({ name: text })
const metrics = z.object({
  metrics: z.record(
    text,
    z.object({ value: nullable, unit: text, numerator: nullable, denominator: nullable }),
  ),
})
const workflowStep = z.object({
  id: text,
  step: text,
  state: text,
  route: text,
  due: num,
  name: text.nullable(),
  reason: text,
  recheck: text.nullable(),
})
const runSummary = z.object({
  id: text,
  kind: text,
  control: text,
  created: num,
  total: num,
  completed: num,
  failed: num,
  blocked: num,
  job_id: text.nullable(),
  title: text.nullable(),
  company: text.nullable(),
  search_date: text.nullable(),
  mail_category: text.nullable(),
  sender_domain: text.nullable(),
  steps: z.array(workflowStep),
})
const workflowPage = z.object({ items: z.array(runSummary), total: num, offset: num })
const workflowViews = { open: 'Open workflows', history: 'History' }
const workflowKinds: Record<string, string> = {
  daily: 'Daily job search',
  saic: 'SAIC review',
  supplement: 'Platform search',
  gmail: 'Gmail sync',
  mail_review: 'Inbox review',
  networking: 'Contact research',
  assessment: 'Job assessment',
}
const purposes = {
  answer_draft: 'Answer drafts',
  qualification: 'Qualification advice',
  inbox: 'Inbox advice',
}

function usd(amount?: number | null) {
  return amount == null ? null : amount / 1_000_000
}

function micros(data: FormData, name: string) {
  const raw = field(data, name)
  return raw ? Math.round(Number(raw) * 1_000_000) : null
}

export function Budget() {
  const { data, error } = useQuery('model_settings', modelSettings, {}, false)
  const [purpose, setPurpose] = useState('answer_draft')
  const action = useAction()
  if (!data) return <Loading error={error} />
  const policy = data.configuration[purpose]
  return (
    <>
      <div className="between">
        <h3>Optional OpenAI API</h3>
        <Badge value={data.permitted ? 'eligible' : 'off'}>{data.permitted ? 'Enabled' : 'Off'}</Badge>
      </div>
      <p>
        Discovery and scoring run locally. A signed-in Dot or Codex handoff is separate. The API needs its own
        credential, current prices, budget and explicit permission.
      </p>
      <p>
        Enter USD per million tokens for the requested model. A configuration change turns off paid calls.
        Daily budgets reset at midnight UTC.
      </p>
      <label>
        Purpose
        <select value={purpose} onChange={(e) => setPurpose(e.target.value)}>
          {Object.entries(purposes).map(([key, name]) => (
            <option key={key} value={key}>
              {name}
            </option>
          ))}
        </select>
      </label>
      <Form
        key={purpose + JSON.stringify(policy)}
        button="Save model settings"
        save={(f) => ({
          name: 'set_model_settings',
          body: {
            purpose,
            config: {
              model: field(f, 'model'),
              input_microusd_per_million: micros(f, 'input'),
              output_microusd_per_million: micros(f, 'output'),
              cached_microusd_per_million: micros(f, 'cached'),
              cache_write_microusd_per_million: micros(f, 'write'),
              daily_budget_microusd: micros(f, 'budget'),
            },
          },
        })}
      >
        <div className="form-grid">
          <label>
            Model ID
            <input required name="model" defaultValue={policy?.model} />
          </label>
          <NumberInput
            name="budget"
            title="Daily budget (USD)"
            step={0.000001}
            min={0.000001}
            value={usd(policy?.daily_budget_microusd)}
          />
          <NumberInput
            name="input"
            title="Input rate"
            step={0.000001}
            min={0.000001}
            value={usd(policy?.input_microusd_per_million)}
          />
          <NumberInput
            name="output"
            title="Output rate"
            step={0.000001}
            min={0.000001}
            value={usd(policy?.output_microusd_per_million)}
          />
          <NumberInput
            optional
            name="cached"
            title="Cached input rate"
            step={0.000001}
            value={usd(policy?.cached_microusd_per_million)}
          />
          <NumberInput
            optional
            name="write"
            title="Cache write rate"
            step={0.000001}
            min={0.000001}
            value={usd(policy?.cache_write_microusd_per_million)}
          />
        </div>
      </Form>
      {policy && (
        <button
          className="danger"
          disabled={action.busy}
          onClick={() => action.submit('set_model_settings', { purpose, config: null }, 'Model removed')}
        >
          Remove this configuration
        </button>
      )}
      <Alert error={action.error} />
    </>
  )
}

export function Usage() {
  const { data, error } = useQuery('model_usage', costs, {}, false)
  const report = useQuery('operational_metrics', metrics, {}, false)
  const [backup, setBackup] = useState('')
  const action = useAction()
  return (
    <>
      <h3>Local backup</h3>
      <p>
        Save a verified database copy under your private data directory. Backups contain personal data and
        documents. Reconnect credentials separately after restoring.
      </p>
      <button
        className="primary"
        disabled={action.busy}
        onClick={() =>
          action.run(async () => {
            const result = await read('create_backup', snapshot)
            setBackup(result.name)
          }, 'Backup verified')
        }
      >
        <Archive size={15} />
        Create backup
      </button>
      {backup && <code>backups\{backup}</code>}
      <Alert error={action.error} />
      <h3>Model usage · 7 days</h3>
      <Alert error={error} />
      {data && !data.summary.length && <p>No recorded provider requests.</p>}
      {data?.summary.map((m) => (
        <div className="row" key={m.provider + m.purpose}>
          <strong>
            {pretty(m.purpose)} · {m.provider}
          </strong>
          <p>
            {m.attempts} requests · {m.input_tokens ?? 'Unknown'} input · {m.output_tokens ?? 'Unknown'}{' '}
            output
          </p>
          <small>
            Estimated known cost ·{' '}
            {m.estimated_microusd == null ? 'Unknown' : '$' + usd(m.estimated_microusd)} ·{' '}
            {m.pending_attempts} pending · {m.missing_usage_attempts} missing usage ·{' '}
            {m.unknown_price_attempts} missing price
          </small>
        </div>
      ))}
      <p>Signed-in handoff usage is unavailable. Missing costs and usage are kept separate from zero.</p>
      <h3>Workflow metrics · 30 days</h3>
      <p>
        Rates include recorded outcomes only. A dash means there is insufficient evidence or no applicable
        activity. Cost per confirmed application divides recorded provider spend by confirmed applications in
        this period.
      </p>
      <Alert error={report.error} />
      <div>
        {Object.entries(report.data?.metrics || {}).map(([key, m]) => (
          <div key={key} className="between row">
            <span>{pretty(key)}</span>
            <strong title={m.unit}>
              {m.value == null
                ? '—'
                : m.unit.startsWith('microdollars')
                  ? '$' +
                    (m.value / 1_000_000).toLocaleString('en-US', {
                      minimumFractionDigits: 2,
                      maximumFractionDigits: 6,
                    })
                  : m.unit === 'fraction'
                    ? (m.value * 100).toFixed(1) + '% (' + m.numerator + '/' + m.denominator + ')'
                    : m.value.toLocaleString(undefined, { maximumFractionDigits: 2 }) +
                      (m.unit.startsWith('seconds') ? ' s' : '')}
            </strong>
          </div>
        ))}
      </div>
    </>
  )
}

const workflowStepNames: Record<string, string> = {
  fetch_source: 'Job board',
  rank_search: 'Rank jobs',
  rank_opening: 'Assess this job',
  sync_inbox: 'Gmail sync',
  review_mail: 'Match mail to application',
  research: 'Contact research',
  apply: 'Apply',
}

function workflowStepState(step: z.infer<typeof workflowStep>) {
  const ranking = step.step === 'rank_search' || step.step === 'rank_opening'
  if (ranking && step.state === 'waiting_person') return 'Waiting for Codex retry'
  if (step.state === 'retry') return (ranking ? 'Codex retry at ' : 'Retry at ') + dateLabel(step.due)
  if (step.state === 'waiting_dot') return 'Waiting for Dot'
  if (step.state === 'waiting_person') return 'Needs input'
  if (step.state === 'waiting_model') return 'Waiting for Codex'
  if (step.state === 'waiting_service') return 'Waiting for service'
  if (step.state === 'waiting_receipt') return 'Awaiting confirmation'
  if (step.state === 'ready') return 'Queued'
  return pretty(step.state)
}

export function Workflows() {
  const [view, setView] = useState('open')
  const [offset, setOffset] = useState(0)
  const [cancellation, setCancellation] = useState<{ id: string; label: string; kind: string }>()
  const limit = 20
  const { data, error } = useQuery('workflow_page', workflowPage, { view, offset, limit })
  const action = useAction()
  const { go, inspect } = useApp()
  return (
    <>
      <Alert error={cancellation ? undefined : action.error} />
      <Tabs
        items={workflowViews}
        current={view}
        label="Workflow views"
        choose={(next) => {
          if (next === view) return
          setView(next)
          setOffset(0)
        }}
      />
      {!data && <Loading error={error} />}
      {data && !data.items.length && (
        <Empty title={view === 'open' ? 'No open workflows' : 'No workflow history'} icon={CalendarClock} />
      )}
      {data?.items.map((run) => {
        const kind = workflowKinds[run.kind] ?? pretty(run.kind)
        const title = run.title || kind
        const mail = [run.mail_category && pretty(run.mail_category), run.sender_domain]
          .filter(Boolean)
          .join(' · ')
        const label = run.company ? title + ' at ' + run.company : mail ? title + ' · ' + mail : title
        const job = run.job_id
        const states = [
          ...new Set(run.steps.filter((step) => step.state !== 'failed').map(workflowStepState)),
        ]
        const active = run.control === 'active'
        const scoringPaused = run.steps.some(
          (step) => ['rank_opening', 'rank_search'].includes(step.step) && step.state === 'waiting_person',
        )
        const rechecked = run.steps.filter((step) => step.recheck).length
        const summary = [
          run.total > 1 ? `${run.completed} of ${run.total} steps done` : '',
          run.failed ? `${run.failed} failed` : '',
          rechecked ? `${rechecked} rechecked` : '',
          run.blocked ? `${run.blocked} blocked` : '',
        ].filter(Boolean)
        return (
          <article className="row stack tight workflow-run" aria-label={label} key={run.id}>
            <div className="between">
              <strong>{title}</strong>
              <Badge value={run.control}>
                {active && states.length === 1 ? states[0] : pretty(run.control)}
              </Badge>
            </div>
            {run.company && (
              <small>
                {run.company} · {kind}
              </small>
            )}
            {mail && <small>{mail}</small>}
            {active && states.length > 1 && <small className="workflow-state">{states.join(' · ')}</small>}
            {run.search_date && (
              <small>Search date · {dateLabel(run.search_date + 'T12:00:00', false)}</small>
            )}
            <small>{[dateLabel(run.created), ...summary].join(' · ')}</small>
            {run.steps.length > 0 &&
              (run.steps.length > 1 ||
                run.steps[0].reason ||
                run.steps[0].name ||
                run.steps[0].recheck ||
                run.steps[0].state === 'blocked') && (
                <details className="workflow-details">
                  <summary>
                    {run.steps.length} {run.steps.length === 1 ? 'step detail' : 'step details'}
                  </summary>
                  <ul>
                    {run.steps.map((step) => (
                      <li key={step.id}>
                        <div className="inline wrap">
                          <strong>{step.name || workflowStepNames[step.step] || pretty(step.step)}</strong>
                          <Badge value={step.state}>{workflowStepState(step)}</Badge>
                        </div>
                        {step.reason &&
                          !(step.recheck && step.reason === 'A complete source read was unavailable.') && (
                            <p>{taskReason(step.reason)}</p>
                          )}
                        {step.recheck && <p>Recheck · {step.recheck}</p>}
                        {active &&
                          step.state === 'blocked' &&
                          (step.step === 'apply' ? (
                            <button onClick={() => go('Applications', 'recovery')}>
                              Review applications
                            </button>
                          ) : step.route === 'dot' &&
                            ['research', 'supplement', 'review_mail', 'investigate'].includes(step.step) ? (
                            <button
                              disabled={action.busy}
                              onClick={() =>
                                action.submit('resume_research', { node_id: step.id }, 'Task reopened')
                              }
                            >
                              Reopen task
                            </button>
                          ) : null)}
                      </li>
                    ))}
                  </ul>
                </details>
              )}
            <div className="inline wrap">
              {job && <button onClick={() => inspect(job)}>Open application</button>}
              {active && scoringPaused && <button onClick={() => go('Overview')}>Open shortlist</button>}
              {run.kind === 'mail_review' && (
                <button onClick={() => go('Applications', 'inbox_review')}>Review inbox</button>
              )}
              {view === 'open' && (
                <>
                  <button
                    aria-label={run.control === 'paused' ? 'Resume workflow' : 'Pause workflow'}
                    disabled={action.busy}
                    onClick={() =>
                      action.submit(
                        'control_run',
                        { run_id: run.id, action: run.control === 'paused' ? 'resume' : 'pause' },
                        'Workflow updated',
                      )
                    }
                  >
                    {run.control === 'paused' ? 'Resume' : 'Pause'}
                  </button>
                  <button
                    aria-label="Cancel workflow"
                    className="quiet"
                    disabled={action.busy}
                    onClick={() => setCancellation({ id: run.id, label, kind: run.kind })}
                  >
                    Cancel
                  </button>
                </>
              )}
            </div>
          </article>
        )
      })}
      {data && <Pager offset={data.offset} size={limit} total={data.total} move={setOffset} />}
      {cancellation && (
        <Dialog
          title="Cancel this workflow?"
          close={() => {
            if (!action.busy) setCancellation(undefined)
          }}
        >
          <div className="stack">
            <strong>{cancellation.label}</strong>
            <small>Run ID · {cancellation.id}</small>
            <p>
              Cancelling stops the remaining steps
              {cancellation.kind === 'daily' && ' and any linked platform searches'}. An application or
              message already sent may still need reconciliation.
            </p>
            <div className="inline wrap">
              <button disabled={action.busy} onClick={() => setCancellation(undefined)}>
                Keep workflow
              </button>
              <button
                className="danger"
                disabled={action.busy}
                onClick={async () => {
                  if (
                    await action.submit(
                      'control_run',
                      { run_id: cancellation.id, action: 'cancel' },
                      'Workflow cancelled',
                    )
                  ) {
                    setCancellation(undefined)
                  }
                }}
              >
                Cancel workflow
              </button>
            </div>
            <Alert error={action.error} />
          </div>
        </Dialog>
      )}
    </>
  )
}
