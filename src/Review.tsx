import { useDeferredValue, useEffect, useState } from 'react'
import { ChevronDown, CircleCheck, FileSearch, Inbox, Mail, RefreshCw } from 'lucide-react'
import { z } from 'zod'
import { call, dateLabel, pretty, read } from './client'
import { Alert, Badge, Empty, Find, LinkOut, Loading, useAction, useApp, useQuery } from './ui'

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
    receipt_job_id: str.nullable(),
    receipt_proven: z.number(),
    verified: z.number(),
    position: z.number(),
    received_at: z.number(),
    job_id: str.nullable(),
    conversation_id: str.nullable(),
    review: z.number(),
    review_note: str.nullable(),
  }),
)
const matches = z.object({
  items: z.array(z.object({ job_id: str, title: str, company: str, requisition: str.nullable() })),
})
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

type ReviewTarget = { purpose: 'qualification' | 'inbox'; subject_id: string }
type Target = ReviewTarget | { question_id: string }

export function ReviewAdvice(target: ReviewTarget) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button type="button" className="text" aria-expanded={open} onClick={() => setOpen(!open)}>
        <FileSearch size={16} />
        Review with selected evidence <ChevronDown size={15} />
      </button>
      {open && <Evidence target={target} />}
    </>
  )
}

function Evidence({ target }: { target: Target }) {
  const isAnswer = 'question_id' in target
  const { data, error } = useQuery(isAnswer ? 'question_evidence' : 'review_evidence', preview, target, false)
  if (!data) return <Loading error={error} />
  if (!data.draftable || !data.items.length)
    return (
      <p>
        {isAnswer
          ? 'Enter a direct personal answer. No supported drafting context is available.'
          : 'Review this record directly. No suitable excerpts are available.'}
      </p>
    )
  return <EvidenceSelection key={data.version} target={target} data={data} />
}

function EvidenceSelection({ target, data }: { target: Target; data: z.infer<typeof preview> }) {
  const { status } = useApp()
  const isAnswer = 'question_id' in target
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
                setHandoff(
                  JSON.stringify(
                    await call(isAnswer ? 'answer_handoff' : 'review_handoff', { ...params, route }),
                    null,
                    2,
                  ),
                ),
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
                setAdvice(await read(isAnswer ? 'suggest_answer' : 'suggest_review', draft, params))
              })
            }
          >
            {isAnswer ? 'Request paid draft' : 'Request paid review'}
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
        ) : isAnswer ? (
          <p>Review the new draft below.</p>
        ) : (
          <div className="stack tight" role="status">
            <h3>Suggested interpretation</h3>
            <p className="prose">{advice.suggestion}</p>
            <strong>Cited evidence</strong>
            {advice.evidence.map((e) => (
              <small key={e.id}>{e.text}</small>
            ))}
            <small>Check the original before deciding. No status or approval has changed.</small>
          </div>
        ))}
      <Alert error={action.error} />
    </div>
  )
}

export function Messages({ jobId }: { jobId?: string }) {
  const [review, setReview] = useState(!jobId)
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
  const [expanded, setExpanded] = useState(inJob)
  const [edit, setEdit] = useState(false)
  const action = useAction()
  const selected = m.job_id
  return (
    <section className="panel mail">
      <button className="line" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
        <Mail size={17} />
        <span>
          {m.subject || 'No subject'}
          <small>
            {m.sender} · {dateLabel(m.received_at)}
          </small>
        </span>
        <Badge value={m.category}>
          {m.category === 'recruiter' && !selected ? 'Recruiter opportunity' : undefined}
        </Badge>
        <ChevronDown size={15} />
      </button>
      {expanded && (
        <div className="pad stack">
          {!m.verified && (
            <p className="notice">Unverified sender. Check this message before relying on it.</p>
          )}
          {selected && m.category === 'receipt' && (
            <p className="notice">
              {m.receipt_proven
                ? 'This message confirms the linked application.'
                : 'Filed as correspondence only. Check submission evidence before retrying.'}
            </p>
          )}
          {selected && !!m.review && (
            <p>
              Review this link before applying. Job Bot found no matching attempt at the time of this message.
            </p>
          )}
          {m.review_note && (
            <p className="notice">
              <strong>Research note</strong> {m.review_note}
            </p>
          )}
          <p className="prose">{m.body}</p>
          {!!m.review && <ReviewAdvice purpose="inbox" subject_id={m.id} />}
          {m.links.map((link, i) => (
            <div className="inline wrap" key={link}>
              <LinkOut url={link}>Job link {i + 1}</LinkOut>
              <button
                disabled={action.busy}
                onClick={() =>
                  action.run(async () => {
                    const saved = await read('import_url', z.object({ job_id: str }), { url: link })
                    inspect(saved.job_id)
                  })
                }
              >
                Import for review
              </button>
            </div>
          ))}
          {m.conversation_id && m.category !== 'networking' && (
            <small>Also saved in Networking. Updating this job link keeps the conversation.</small>
          )}
          {m.category !== 'networking' && (
            <div className="inline wrap">
              {!inJob && selected && (
                <button className="text" onClick={() => inspect(selected)}>
                  Open linked job
                </button>
              )}
              <button onClick={() => setEdit(!edit)}>
                {edit ? 'Cancel' : selected ? 'Correct link' : 'Link to job'}
              </button>
              <button
                disabled={action.busy}
                onClick={() => {
                  if (
                    selected &&
                    !confirm('Remove this message from the application and recalculate its status?')
                  )
                    return
                  void action.submit(
                    'link_message',
                    { message_id: m.id, category: m.category, job_id: null },
                    'Message reviewed',
                  )
                }}
              >
                {selected ? 'Unlink' : 'Dismiss'}
              </button>
            </div>
          )}
          {edit && <CorrectLink item={m} close={() => setEdit(false)} />}
          <Alert error={action.error} />
        </div>
      )}
    </section>
  )
}

function CorrectLink({ item, close }: { item: z.infer<typeof messages>[number]; close: () => void }) {
  const [query, setQuery] = useState('')
  const [category, setCategory] = useState(item.category)
  const [job, choose] = useState(item.review && item.job_id ? item.job_id : '')
  const action = useAction()
  const search = useDeferredValue(query)
  const { data, error } = useQuery(
    'list_applications',
    matches,
    { search, view: search.trim() ? 'all' : 'pipeline', limit: 20 },
    false,
  )
  return (
    <form
      className="inset stack"
      onSubmit={async (e) => {
        e.preventDefault()
        if (
          item.receipt_proven &&
          (item.job_id !== job || category !== 'receipt') &&
          !confirm('Withdraw this message as proof for the original application and recalculate its status?')
        )
          return
        if (
          category === 'receipt' &&
          item.receipt_job_id === job &&
          !confirm('Does this message positively confirm receipt for the selected opening?')
        )
          return
        if (
          await action.submit(
            'link_message',
            { message_id: item.id, job_id: job, category },
            'Message linked',
          )
        )
          close()
      }}
    >
      <Find
        label="Find an opening"
        value={query}
        onChange={(v) => {
          setQuery(v)
          choose('')
        }}
      />
      <label>
        Opening
        <select required value={job} onChange={(e) => choose(e.target.value)}>
          <option value="">Select opening</option>
          {data?.items.map((j) => (
            <option key={j.job_id} value={j.job_id}>
              {j.company} · {j.title} {j.requisition}
            </option>
          ))}
        </select>
      </label>
      <label>
        Category
        <select value={category} onChange={(e) => setCategory(e.target.value)}>
          {['receipt', 'assessment', 'interview', 'rejection', 'offer', 'recruiter', 'alert', 'other'].map(
            (v) => (
              <option value={v} key={v}>
                {pretty(v)}
              </option>
            ),
          )}
        </select>
      </label>
      {category === 'receipt' && job && item.receipt_job_id !== job && (
        <p className="notice">
          Saving this link cannot confirm submission. If you verified it separately, record that evidence on
          the application.
        </p>
      )}
      <Alert error={error || action.error} />
      <button className="primary" disabled={action.busy}>
        Save link
      </button>
    </form>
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
