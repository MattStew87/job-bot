import { z } from 'zod'
import { field } from './Profile'
import { Alert, useAction } from './ui'

export const reviewSchema = z.object({
  revision: z.string(),
  editable: z.boolean(),
  check_browser: z.boolean(),
  evidence: z.record(z.string(), z.string()),
  clarifications: z.record(z.string(), z.string()).default({}),
  assessment: z
    .object({ state: z.string(), reason: z.string(), control: z.string(), run_id: z.string() })
    .nullish(),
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
            <small>For this opening only. An eligible job may proceed automatically.</small>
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
              {confirmed ? 'Withdraw confirmation' : 'Confirm and continue'}
            </button>
          </>
        )}
      </form>
    </details>
  )
}

export function Clarification({ jobId, review, question }: { question: string } & ReviewProps) {
  const action = useAction()
  const note = review.clarifications[question]
  function save(value: string | null, stopped: boolean) {
    void action.submit(
      'set_requirement_evidence',
      {
        job_id: jobId,
        revision: review.revision,
        question,
        note: value,
        clarification: true,
        previous_browser_stopped: stopped,
      },
      value ? 'Facts saved for assessment' : 'Clarification withdrawn',
    )
  }
  return (
    <details className="inset">
      <summary>{note ? 'Saved factual clarification' : 'Provide missing facts'}</summary>
      <form
        className="stack tight"
        onSubmit={(e) => {
          e.preventDefault()
          const form = new FormData(e.currentTarget)
          const submitter = (e.nativeEvent as SubmitEvent).submitter as HTMLButtonElement | null
          save(submitter?.value === 'withdraw' ? null : field(form, 'note'), form.has('stopped'))
        }}
      >
        <strong>{question}</strong>
        {review.editable ? (
          <>
            <label>
              Facts you can verify
              <textarea name="note" rows={3} required maxLength={1500} defaultValue={note || ''} />
            </label>
            <small>Codex will check this opening again. An eligible job may proceed automatically.</small>
            <BrowserCheck review={review} />
            <Alert error={action.error} />
            <div className="inline wrap">
              <button className="primary" disabled={action.busy}>
                Save facts for review
              </button>
              {note && (
                <button value="withdraw" formNoValidate disabled={action.busy}>
                  Withdraw clarification
                </button>
              )}
            </div>
          </>
        ) : (
          <p className="prose">{note}</p>
        )}
      </form>
    </details>
  )
}
