import { z } from 'zod'
import { field, NumberInput, numberValue } from './Profile'
import { Alert, useAction } from './ui'

const optional = z.string().nullish()
export const editablePosting = z.object({
  url: z.string(),
  apply_url: optional,
  description: optional,
  location: optional,
  requisition: optional,
  arrangement: optional,
  expires: optional,
  salary_min: z.number().nullish(),
  salary_max: z.number().nullish(),
  possible_repost: z.boolean().optional(),
})
export const reviewSchema = z.object({
  revision: z.string(),
  editable: z.boolean(),
  check_browser: z.boolean(),
  evidence: z.record(z.string(), z.string()),
  changes: z.array(z.object({ fields: z.array(z.string()), created: z.number() })),
})
type Review = z.infer<typeof reviewSchema>
type ReviewProps = { jobId: string; review: Review }

function BrowserCheck({ review }: { review: Review }) {
  if (!review.check_browser) return null
  return (
    <label className="check">
      <input type="checkbox" name="stopped" required />I verified the previous browser stopped without
      submitting.
    </label>
  )
}

export function CorrectPosting({
  jobId,
  review,
  job,
}: { job: z.infer<typeof editablePosting> } & ReviewProps) {
  const action = useAction()
  if (!review.editable) return null
  return (
    <details>
      <summary>Correct posting details</summary>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          const form = new FormData(e.currentTarget)
          const changes: Record<string, string | number | null> = {}
          for (const k of [
            'url',
            'apply_url',
            'location',
            'description',
            'arrangement',
            'requisition',
            'expires',
          ] as const) {
            const value = field(form, k)
            const initial = job[k] || (k === 'arrangement' ? 'unknown' : '')
            if (form.has(k) && value !== initial.trim()) changes[k] = value
          }
          for (const k of ['salary_min', 'salary_max'] as const) {
            const value = numberValue(form, k)
            if (value !== (job[k] ?? null)) changes[k] = value
          }
          void action.submit(
            'correct_posting',
            {
              job_id: jobId,
              revision: review.revision,
              changes,
              same_opening: form.has('same'),
              distinct_opening: form.has('distinct'),
              previous_browser_stopped: form.has('stopped'),
            },
            'Posting updated for review',
          )
        }}
      >
        <p>
          Check these details against the employer’s listing. Changes preserve history and holds, clear
          previous qualification confirmations and require a new review before applying.
        </p>
        <label>
          Posting URL
          <input type="url" name="url" required defaultValue={job.url} />
        </label>
        <label>
          Application URL
          <input
            type="url"
            name="apply_url"
            defaultValue={job.apply_url ?? ''}
            placeholder="Use the posting link"
          />
        </label>
        {!job.requisition && (
          <label>
            Requisition number
            <input name="requisition" maxLength={150} />
          </label>
        )}
        <div className="form-grid">
          <label>
            Location
            <input name="location" defaultValue={job.location ?? ''} maxLength={500} />
          </label>
          <label>
            Work arrangement
            <select name="arrangement" defaultValue={job.arrangement || 'unknown'}>
              <option value="unknown">Unspecified</option>
              <option value="remote">Remote</option>
              <option value="hybrid">Hybrid</option>
              <option value="onsite">On site</option>
            </select>
          </label>
          <NumberInput name="salary_min" title="Minimum annual USD" value={job.salary_min ?? null} optional />
          <NumberInput name="salary_max" title="Maximum annual USD" value={job.salary_max ?? null} optional />
        </div>
        <label>
          Expiration date or ISO timestamp
          <input name="expires" maxLength={60} placeholder="YYYY-MM-DD" defaultValue={job.expires ?? ''} />
        </label>
        <label>
          Posting description
          <textarea name="description" rows={8} defaultValue={job.description ?? ''} />
        </label>
        {job.possible_repost && (
          <label className="check">
            <input name="distinct" type="checkbox" />I checked prior applications and verified this is a
            distinct opening.
          </label>
        )}
        <BrowserCheck review={review} />
        <label className="check">
          <input type="checkbox" name="same" required />I verified the employer, title and links belong to
          this same opening.
        </label>
        <Alert error={action.error} />
        <button disabled={action.busy}>Save posting for review</button>
      </form>
    </details>
  )
}

export function Requirement({ jobId, review, question }: { question: string } & ReviewProps) {
  const action = useAction()
  const confirmed = Object.hasOwn(review.evidence, question)
  return (
    <details className="inset">
      <summary>{confirmed ? 'Confirmed for this opening' : 'Confirm a requirement'}</summary>
      <form
        className="stack tight"
        onSubmit={(e) => {
          e.preventDefault()
          const form = new FormData(e.currentTarget)
          void action.submit(
            'set_requirement_evidence',
            {
              job_id: jobId,
              revision: review.revision,
              question,
              note: confirmed ? null : field(form, 'note'),
              previous_browser_stopped: form.has('stopped'),
            },
            confirmed ? 'Confirmation withdrawn' : 'Requirement confirmed',
          )
        }}
      >
        <strong>{question}</strong>
        {confirmed ? (
          <p className="prose">{review.evidence[question]}</p>
        ) : (
          <>
            <label>
              How you meet this requirement
              <textarea name="note" rows={3} required maxLength={1500} />
            </label>
            <small>Private to this opening. This won’t fill a form or start an application.</small>
            <label className="check">
              <input type="checkbox" required />I meet this specific requirement.
            </label>
          </>
        )}
        {review.editable && (
          <>
            <BrowserCheck review={review} />
            {confirmed && <small>Withdrawing requires a fresh review before applying.</small>}
            <Alert error={action.error} />
            <button disabled={action.busy}>
              {confirmed ? 'Withdraw confirmation' : 'Save confirmation'}
            </button>
          </>
        )}
      </form>
    </details>
  )
}
