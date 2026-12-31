import { useEffect, useState } from 'react'
import { ChevronDown, CircleCheck, FileSearch, Inbox, Mail, RefreshCw } from 'lucide-react'
import { z } from 'zod'
import { call, dateLabel, pretty, read } from './client'
import { Alert, Badge, Empty, LinkOut, Loading, useAction, useApp, useQuery } from './ui'

const str = z.string()
const excerpt = z.object({ id: str, text: str })
const questions = z.array(
  z.object({
    id: str,
    scope: str,
    field: z.object({ prompt: str, description: str, kind: str, options: z.array(str) }),
    jobs: z
      .array(
        z.object({
          id: str,
          job_id: str,
          title: str,
          company: str,
          suggestion: str.nullable(),
          evidence: z.array(excerpt),
        }),
      )
      .min(1),
  }),
)
const preview = z.object({
  question: str,
  draftable: z.boolean(),
  items: z.array(excerpt),
  version: str,
  configured: z.boolean(),
})
const draft = z.object({ suggestion: str.nullable(), evidence: z.array(excerpt) })
const messages = z.array(
  z.object({
    id: str,
    subject: str,
    sender: str,
    body: str,
    category: str,
    links: z.array(str),
    verified: z.number(),
    position: z.number(),
    received_at: z.number(),
    job_id: str.nullable(),
    review: z.number(),
    can_acknowledge: z.boolean().optional(),
    review_reason: str.nullable(),
    review_note: str.nullable(),
  }),
)
const challenges = z.array(z.object({ id: str, sender: str, received_at: z.number() }))
const verification = z.object({ code: str })

export function Questions() {
  const { data, error } = useQuery('needs_answer', questions)
  if (!data) return <Loading error={error} />
  if (!data.length)
    return (
      <Empty title="No unanswered questions" icon={CircleCheck}>
        <p>New form questions will be grouped here when a personal answer is needed.</p>
      </Empty>
    )
  return (
    <>
      <p>
        Answer once for matching questions or keep your answer specific to one opening. Ready applications
        resume automatically.
      </p>
      {data.map((item) => (
        <Question key={item.id} item={item} />
      ))}
    </>
  )
}

function Question({ item: q }: { item: z.infer<typeof questions>[number] }) {
  const { inspect } = useApp()
  const [answers, setAnswers] = useState<Record<string, string>>({})
  const [reuse, setReuse] = useState(false)
  const [selected, setSelected] = useState([q.id])
  const [show, setShow] = useState(false)
  const action = useAction()
  const { field } = q
  const current = q.jobs.filter((j) => selected.includes(j.id))
  const opening = current[0]
  const selectedId = opening?.id
  const answer = selectedId ? (answers[selectedId] ?? '') : ''
  function setAnswer(value: string) {
    if (selectedId) setAnswers((previous) => ({ ...previous, [selectedId]: value }))
  }
  return (
    <form
      className="panel pad stack"
      onSubmit={(e) => {
        e.preventDefault()
        if (!selectedId) return
        void action.submit(
          'answer_question',
          { question_id: selectedId, answer, reuse, question_ids: current.map((job) => job.id) },
          'Answer saved',
        )
      }}
    >
      <div className="between wrap">
        <span className="overline">
          {q.jobs.length === 1 ? 'One opening' : q.jobs.length + ' matching openings'}
        </span>
        <Badge value="needs_answer">
          {q.scope === 'job' ? 'This job only' : q.scope === 'employer' ? 'Employer scope' : 'Reusable'}
        </Badge>
      </div>
      <div>
        <h2>{field.prompt}</h2>
        {field.description && <p className="prose">{field.description}</p>}
      </div>
      {q.scope !== 'job' && (
        <label className="check">
          <input
            type="checkbox"
            checked={reuse}
            onChange={(e) => {
              setReuse(e.target.checked)
              setSelected([selectedId || q.id])
            }}
          />
          Reuse for equivalent questions {q.scope === 'global' ? 'across employers' : 'at this employer'}
        </label>
      )}
      <div className="stack tight">
        {q.jobs.map((job) => (
          <div key={job.id} className="inline wrap">
            {q.jobs.length > 1 && (
              <input
                type={reuse ? 'checkbox' : 'radio'}
                name="scope"
                aria-label={'Use answer for ' + job.company}
                checked={selected.includes(job.id)}
                onChange={(e) =>
                  setSelected(
                    !reuse
                      ? [job.id]
                      : e.target.checked
                        ? [...selected, job.id]
                        : selected.filter((x) => x !== job.id),
                  )
                }
              />
            )}
            <button className="text" type="button" onClick={() => inspect(job.job_id)}>
              {job.company} · {job.title}
            </button>
          </div>
        ))}
      </div>
      {!field.options.length && !/^(yes|no|do |have |can |will |are |did |would )/i.test(field.prompt) && (
        <>
          <button type="button" className="text" onClick={() => setShow(!show)}>
            <FileSearch size={16} />
            Review supporting evidence <ChevronDown size={15} />
          </button>
          {show && selectedId && <Evidence target={{ question_id: selectedId }} />}
        </>
      )}
      {opening?.suggestion && (
        <div className="inset stack tight">
          <h3>Suggested draft for {opening.company}</h3>
          <p className="prose">{opening.suggestion}</p>
          {opening.evidence.map((e) => (
            <small key={e.id}>{e.text}</small>
          ))}
          <button type="button" onClick={() => setAnswer(opening.suggestion || '')}>
            Use and edit
          </button>
        </div>
      )}
      <label>
        Your answer
        {field.options.length ? (
          <select value={answer} disabled={!selectedId} required onChange={(e) => setAnswer(e.target.value)}>
            <option value="">Choose an answer</option>
            {field.options.map((o) => (
              <option key={o}>{o}</option>
            ))}
          </select>
        ) : (
          <textarea
            required
            maxLength={5000}
            rows={field.kind === 'textarea' ? 5 : 2}
            disabled={!selectedId}
            value={answer}
            onChange={(e) => setAnswer(e.target.value)}
          />
        )}
      </label>
      <Alert error={action.error} />
      <div className="actions">
        <button className="primary" disabled={action.busy || !current.length || !answer.trim()}>
          {current.length > 1 ? 'Save for ' + current.length + ' openings' : 'Save answer'}
        </button>
      </div>
    </form>
  )
}

type Target = { question_id: string }

function Evidence({ target }: { target: Target }) {
  const { data, error } = useQuery('question_evidence', preview, target, false)
  if (!data) return <Loading error={error} />
  if (!data.draftable || !data.items.length)
    return <p>Enter a direct personal answer. No supported drafting context is available.</p>
  return <EvidenceSelection key={data.version} target={target} data={data} />
}

function EvidenceSelection({ target, data }: { target: Target; data: z.infer<typeof preview> }) {
  const { status } = useApp()
  const [ids, select] = useState<string[]>([])
  const [advice, setAdvice] = useState<z.infer<typeof draft>>()
  const [handoff, setHandoff] = useState('')
  const action = useAction()
  const params = { ...target, version: data.version, evidence_ids: ids }
  const disabled = action.busy || ids.length === 0
  return (
    <div className="inset stack">
      <strong>{data.question}</strong>
      <p>
        Check each excerpt for personal details. Preparing a handoff keeps the text here. A paid request sends
        the question and selected excerpts to the configured API.
      </p>
      {data.items.map((item) => (
        <label className="check" key={item.id}>
          <input
            type="checkbox"
            disabled={action.busy}
            checked={ids.includes(item.id)}
            onChange={(e) => {
              setHandoff('')
              setAdvice(undefined)
              select(e.target.checked ? [...ids, item.id] : ids.filter((x) => x !== item.id))
            }}
          />
          <span>
            <strong>{pretty(item.id.split(':')[0])}</strong> · {item.text}
          </span>
        </label>
      ))}
      <div className="inline wrap">
        {['codex', 'dot'].map((route) => (
          <button
            key={route}
            type="button"
            disabled={disabled}
            onClick={() =>
              action.run(async () =>
                setHandoff(JSON.stringify(await call('answer_handoff', { ...params, route }), null, 2)),
              )
            }
          >
            Prepare for {pretty(route)}
          </button>
        ))}
        {status.permissions.models && data.configured && (
          <button
            type="button"
            disabled={disabled || status.paused}
            onClick={() =>
              action.run(async () => {
                setAdvice(undefined)
                setAdvice(await read('suggest_answer', draft, params))
              })
            }
          >
            Request paid draft
          </button>
        )}
      </div>
      {handoff && (
        <label>
          Private handoff
          <textarea rows={7} readOnly value={handoff} />
        </label>
      )}
      {advice &&
        (!advice.suggestion ? (
          <p>No suggestion returned. Check the evidence and budget.</p>
        ) : (
          <p>Review the new draft below.</p>
        ))}
      <Alert error={action.error} />
    </div>
  )
}

const mailCategories: Record<string, string> = {
  receipt: 'Application received',
  interview: 'Interview',
  followup: 'Follow-ups',
  assessment: 'Assessment',
  recruiter: 'Recruiter',
  rejection: 'Rejection',
  offer: 'Offer',
  alert: 'Job alerts',
  other: 'Other correspondence',
}

export function Messages({ jobId, reviewOnly = false }: { jobId?: string; reviewOnly?: boolean }) {
  const [review, setReview] = useState(reviewOnly)
  const [pages, setPages] = useState<number[]>([])
  const { data, error } = useQuery('list_mail', messages, { job_id: jobId, review, before: pages.at(-1) })
  const { status } = useApp()
  const action = useAction()
  const last = data?.at(-1)
  return (
    <div className="stack">
      {!jobId && (
        <div className="between wrap">
          <label className="check">
            <input
              type="checkbox"
              checked={review}
              onChange={(e) => {
                setPages([])
                setReview(e.target.checked)
              }}
            />
            Only messages needing review
          </label>
          <button
            disabled={!status.connections['gmail-read'] || status.paused || action.busy}
            onClick={() => action.submit('check_inbox', {}, 'Inbox check requested')}
          >
            <RefreshCw size={15} />
            Check Gmail
          </button>
        </div>
      )}
      <Alert error={action.error} />
      {!data ? (
        <Loading error={error} />
      ) : !data.length ? (
        <Empty title="No messages in this view" icon={Inbox}>
          <p>
            {jobId
              ? 'Messages linked to this job will appear here.'
              : 'Only job correspondence and related alerts are kept.'}
          </p>
        </Empty>
      ) : (
        data.map((msg) => <Message key={msg.id} item={msg} inJob={!!jobId} />)
      )}
      <div className="inline">
        {!!pages.length && <button onClick={() => setPages(pages.slice(0, -1))}>Newer</button>}
        {data?.length === 100 && last && (
          <button onClick={() => setPages([...pages, last.position])}>Older</button>
        )}
      </div>
    </div>
  )
}

function Message({ item: m, inJob }: { item: z.infer<typeof messages>[number]; inJob: boolean }) {
  const { inspect } = useApp()
  const [expanded, setExpanded] = useState(false)
  const action = useAction()
  const selected = m.job_id
  const needsReview = !!m.review
  const dismissible = needsReview && m.can_acknowledge
  return (
    <section className="panel mail correspondence">
      <button className="line" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
        <Mail size={17} />
        <span className="mail-heading">
          <strong>{m.subject || 'No subject'}</strong>
          <small>
            {m.sender.includes('@') ? m.sender.split('@').at(-1) + ' · ' : ''}
            {dateLabel(m.received_at)}
          </small>
        </span>
        <Badge value={m.category}>
          {m.category === 'recruiter' && !selected ? 'Recruiter opportunities' : mailCategories[m.category]}
        </Badge>
        <ChevronDown size={15} />
      </button>
      {expanded && (
        <div className="pad stack">
          {m.sender && <small>{m.sender}</small>}
          {needsReview && (
            <p className="notice mail-reason">
              {!m.verified
                ? 'The sender couldn’t be verified.'
                : m.review_reason || 'This message needs review.'}
            </p>
          )}
          {needsReview && selected && !dismissible && (
            <small>
              Applying is blocked to prevent a duplicate. Ask Dot to check this message or skip the job.
            </small>
          )}
          {needsReview && m.review_note && <p>{m.review_note}</p>}
          {m.body && <p className="prose">{m.body}</p>}
          {m.links.map((link, i) => (
            <LinkOut key={link} url={link}>
              Job link {i + 1}
            </LinkOut>
          ))}
          {((!inJob && selected) || dismissible) && (
            <div className="inline wrap">
              {!inJob && selected && (
                <button className="text" onClick={() => inspect(selected)}>
                  Open linked job
                </button>
              )}
              {dismissible && (
                <button
                  disabled={action.busy}
                  onClick={() =>
                    action.submit(
                      'finish_mail_review',
                      { message_id: m.id, category: m.category, job_id: selected ?? null },
                      'Message reviewed',
                    )
                  }
                >
                  {selected ? 'Mark reviewed' : 'Dismiss'}
                </button>
              )}
            </div>
          )}
          <Alert error={action.error} />
        </div>
      )}
    </section>
  )
}

export function Verification({ jobId }: { jobId: string }) {
  const { data, error } = useQuery('verification_messages', challenges, { job_id: jobId })
  const [code, setCode] = useState('')
  const action = useAction()
  useEffect(() => {
    if (!code) return
    const clear = () => setCode('')
    const timer = window.setTimeout(clear, 30000)
    document.addEventListener('visibilitychange', clear)
    return () => {
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', clear)
    }
  }, [code])
  if (!code && !data?.length) return <Alert error={error} />
  return (
    <div className="inset stack">
      <h3>Temporary verification</h3>
      {code ? (
        <div className="inline">
          <code>{code}</code>
          <button onClick={() => setCode('')}>Hide</button>
        </div>
      ) : (
        data?.map((m) => (
          <button
            key={m.id}
            disabled={action.busy}
            onClick={() =>
              action.run(async () => {
                const result = await read('read_verification', verification, {
                  job_id: jobId,
                  message_id: m.id,
                })
                setCode(result.code)
              })
            }
          >
            Reveal once · {m.sender} · {dateLabel(m.received_at)}
          </button>
        ))
      )}
      <Alert error={action.error} />
    </div>
  )
}
