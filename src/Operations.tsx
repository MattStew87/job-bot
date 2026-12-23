import { useState } from 'react'
import { Archive, CalendarClock, RotateCw } from 'lucide-react'
import { z } from 'zod'
import { dateLabel, pretty, read } from './client'
import { Alert, Badge, Empty, Loading, useAction, useApp, useQuery } from './ui'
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
const runs = z.array(
  z.object({
    id: text,
    kind: text,
    control: text,
    created: num,
    total: num,
    completed: num,
    failed: num,
    blocked: num,
  }),
)
const issues = z.array(
  z.object({ id: text, step: text, state: text, reason: text, updated: num, kind: text }),
)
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

export function Workflows() {
  const { data, error } = useQuery('workflow_status', runs)
  const problems = useQuery('work_issues', issues)
  const action = useAction()
  const { go } = useApp()
  if (!data) return <Loading error={error} />
  return (
    <>
      <p>
        Pause or resume an individual workflow. Cancelling stops remaining steps. A submitted application or
        dispatched message still needs reconciliation.
      </p>
      <Alert error={action.error || problems.error} />
      {problems.data?.map((x) => (
        <div className="notice stack tight" key={x.id}>
          <strong>
            {pretty(x.step)} · {pretty(x.state)}
          </strong>
          <p>{x.reason}</p>
          {x.step === 'apply' ? (
            <button onClick={() => go('Applications', 'recovery')}>Review applications</button>
          ) : (
            x.state === 'blocked' && (
              <button onClick={() => action.submit('resume_research', { node_id: x.id }, 'Task reopened')}>
                <RotateCw size={14} />
                Reopen task
              </button>
            )
          )}
        </div>
      ))}
      {!data.length && <Empty title="No workflows yet" icon={CalendarClock} />}
      {data.map((run) => (
        <div className="row stack tight" key={run.id}>
          <div className="between">
            <strong>{pretty(run.kind)}</strong>
            <Badge value={run.control} />
          </div>
          <small>
            {dateLabel(run.created)} · {run.completed} of {run.total} steps done · {run.failed} failed ·{' '}
            {run.blocked} blocked
          </small>
          {['active', 'paused'].includes(run.control) && (
            <div className="inline wrap">
              <button
                disabled={action.busy}
                onClick={() =>
                  action.submit(
                    'control_run',
                    { run_id: run.id, action: run.control === 'paused' ? 'resume' : 'pause' },
                    'Workflow updated',
                  )
                }
              >
                {run.control === 'paused' ? 'Resume workflow' : 'Pause workflow'}
              </button>
              <button
                className="danger"
                disabled={action.busy}
                onClick={() => {
                  if (window.confirm('Cancel the remaining steps of this workflow?'))
                    void action.submit(
                      'control_run',
                      { run_id: run.id, action: 'cancel' },
                      'Workflow cancelled',
                    )
                }}
              >
                Cancel workflow
              </button>
            </div>
          )}
        </div>
      ))}
    </>
  )
}
