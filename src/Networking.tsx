import { useDeferredValue, useEffect, useState } from 'react'
import { Check, FileSearch, MessagesSquare, PencilLine, Plus, Users } from 'lucide-react'
import { z } from 'zod'
import { dateLabel, pretty, read } from './client'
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
  label,
  useAction,
  useApp,
  useQuery,
} from './ui'

const text = z.string(),
  num = z.number()
const evidence = z.object({ topic: text, excerpt: text, url: text })
const route = z.object({ channel: text, recipient: text, observation: text, evidence_url: text })
const receipt = z.object({ id: text, state: text, message_id: text.nullable(), created: num })
const draft = z.object({
  id: text,
  conversation_id: text,
  name: text,
  company: text,
  recipient: text,
  subject: text,
  body: text,
  channel: text,
  action: text,
  state: text,
  digest: text,
  created: num,
  relationship: text,
  approved_at: num.nullable(),
  approval_valid: z.boolean(),
  opted_out: z.boolean(),
  selectable: z.boolean(),
  title: text.nullable(),
  job_id: text.nullable(),
  attachments: z.array(
    z.object({ id: text, name: text.optional(), available: z.boolean(), digest: text.optional() }),
  ),
  evidence: z.array(evidence),
  routes: z.array(route),
  delivery: z.array(receipt),
})
const pageSchema = z.object({
  items: z.array(draft),
  total: num,
  documents: z.array(z.object({ id: text, name: text })),
  sender: text.nullable(),
  selection: z.array(draft),
  selection_limit: num,
})
const conversation = z.array(
  z.object({
    messages: z.array(draft),
    replies: z.array(
      z.object({ id: text, subject: text, body: text.nullable(), sender: text, received: num }),
    ),
  }),
)
const session = z.object({
  id: text,
  status: text,
  job_id: text.nullable(),
  created: num,
  ready: num,
  found: num,
  target: num,
  search_limit: num,
  queries_completed: num,
  deadline: num,
  shortfall: num,
  losses: z.record(text, num),
  limit_reasons: z.array(text),
})
const sessions = z.array(session)
const candidates = session.extend({
  candidates: z.array(
    z.object({
      id: text,
      name: text,
      company: text,
      status: text,
      relationship: text,
      score: num,
      draft_state: text.nullable(),
      evidence: z.array(evidence),
      routes: z.array(route),
      linkedin_check: z
        .object({
          status: z.enum(['inspected', 'profile_not_found', 'unable_to_check']),
          reason: text.optional(),
          source_url: text.optional(),
        })
        .nullable(),
    }),
  ),
  next_queries: z.array(z.object({ id: text, terms: text })),
  criteria: z.object({ job: z.object({ company: text, title: text }).nullable() }),
})
type Draft = z.infer<typeof draft>
type Documents = z.infer<typeof pageSchema>['documents']
const tabs = {
  research: 'Prospects',
  review: 'Drafts',
  sent: 'Contacted',
  replied: 'Replied',
}
const filters: Record<string, string> = {
  ...tabs,
  approved: 'Approved messages',
  declined: 'Declined',
  uncertain: 'Verify delivery',
  jobs: 'Job-specific',
  today: 'Prepared today',
  followup: 'Follow-ups',
}
const pageSize = 15

export function Networking({ section }: { section?: string }) {
  const { go } = useApp()
  const view = section && Object.hasOwn(filters, section) ? section : 'review'
  return (
    <div className="stack">
      <Tabs
        items={tabs}
        current={Object.hasOwn(tabs, view) ? view : 'review'}
        label="Networking views"
        choose={(key) => go('Networking', key)}
      />
      {view === 'research' ? <Research /> : <ReviewQueue view={view} />}
    </div>
  )
}

function ApprovedLink() {
  const { go } = useApp()
  const { data } = useQuery('outreach_page', pageSchema, { view: 'approved', limit: 1 })
  return data && data.total > 0 ? (
    <button onClick={() => go('Networking', 'approved')}>Approved messages · {data.total}</button>
  ) : null
}

function ReviewQueue({ view }: { view: string }) {
  const { status, go } = useApp()
  const [query, setQuery] = useState('')
  const [offset, move] = useState(0)
  const [checked, setChecked] = useState<string[]>([])
  const [review, setReview] = useState<{ channels: string[]; drafts: Draft[] }>()
  const action = useAction()
  const search = useDeferredValue(query)
  const { data, error } = useQuery('outreach_page', pageSchema, {
    view,
    search,
    offset,
    limit: pageSize,
    include_selection: true,
  })
  const selected = data?.selection.filter((d) => checked.includes(d.digest)) || []
  const allChecked = !!selected.length && selected.length === data?.selection.length
  useEffect(() => {
    if (!data) return
    const current = new Set(data.selection.map((d) => d.digest))
    setChecked((previous) => {
      const valid = previous.filter((digest) => current.has(digest))
      return valid.length === previous.length ? previous : valid
    })
    if (offset > 0 && offset >= data.total)
      move(Math.max(0, Math.floor((data.total - 1) / pageSize) * pageSize))
  }, [data, offset])
  const clear = () => {
    setChecked([])
    setReview(undefined)
  }
  const toggle = (digest: string) =>
    setChecked((previous) =>
      previous.includes(digest) ? previous.filter((id) => id !== digest) : [...previous, digest],
    )
  const approval = async () => {
    if (!review || changed) return
    const selections = review.drafts.map((d) => ({
      draft_id: d.id,
      digest: d.digest,
      allow_delivery: canSend(d),
    }))
    if (
      await action.submit(
        'approve_outreach_batch',
        { selections },
        'Approved ' + selections.length + ' messages',
      )
    ) {
      clear()
      move(0)
    }
  }
  const channel = (d: Draft) => (d.channel === 'email' ? 'email' : 'linkedin')
  const canSend = (d: Draft) => !!review?.channels.includes(channel(d))
  const changed = review?.drafts.some(
    (d) =>
      !selected.some((item) => item.digest === d.digest) ||
      canSend(d) !== status.permissions.channels.includes(channel(d)),
  )
  const live = review?.drafts.filter(canSend).length || 0
  return (
    <>
      <div className="inline wrap">
        <Find
          label="Search people or employers"
          value={query}
          onChange={(q) => {
            setQuery(q)
            move(0)
            clear()
          }}
        />
        {view === 'review' && <ApprovedLink />}
        {!Object.hasOwn(tabs, view) && (
          <button onClick={() => go('Networking', 'review')}>Back to drafts</button>
        )}
        <button onClick={() => go('Applications', 'held')}>View holds</button>
      </div>
      {data?.sender && ['authorization_required', 'check_approval', 'interrupted'].includes(data.sender) && (
        <p className="notice">
          Gmail sender · {pretty(data.sender)}. Check connections and delivery history.
        </p>
      )}
      {!data ? (
        <Loading error={error} />
      ) : (
        <>
          <div className="between wrap">
            <h2>
              {filters[view]} · {data.total}
            </h2>
            <small>
              {status.permissions.outreach
                ? 'Review each item before approval.'
                : 'Delivery is off. Enabling a channel requires a fresh review.'}
            </small>
          </div>
          {!!data.selection.length && (
            <label className="check">
              <input
                type="checkbox"
                checked={allChecked}
                ref={(input) => {
                  if (input) input.indeterminate = !!selected.length && !allChecked
                }}
                disabled={data.selection.length > data.selection_limit || query !== search}
                onChange={(e) => setChecked(e.target.checked ? data.selection.map((d) => d.digest) : [])}
              />
              Select all drafts
            </label>
          )}
          {data.selection.length > data.selection_limit && (
            <p className="notice">
              Narrow the search to select up to {data.selection_limit} drafts together.
            </p>
          )}
          {data.items.map((d) => (
            <DraftCard
              key={d.digest}
              item={d}
              documents={data.documents}
              checked={d.selectable && checked.includes(d.digest)}
              toggle={() => toggle(d.digest)}
            />
          ))}
          {!data.items.length && (
            <div className="panel">
              <Empty title="No matching messages" icon={MessagesSquare}>
                <p>Check the research queue for progress and missing contact routes.</p>
                <button onClick={() => go('Networking', 'research')}>View prospects</button>
              </Empty>
            </div>
          )}
          <Pager
            offset={offset}
            size={pageSize}
            total={data.total}
            move={(v) => {
              move(v)
              window.scrollTo(0, 0)
            }}
          />
          {!!selected.length && (
            <div className="selection panel between">
              <span>
                <b>{selected.length}</b> selected
              </span>
              <div className="inline">
                <button
                  className="primary"
                  disabled={selected.length > data.selection_limit || query !== search}
                  onClick={() => setReview({ channels: status.permissions.channels, drafts: selected })}
                >
                  <Check size={16} />
                  Review selected
                </button>
              </div>
            </div>
          )}
          {review && (
            <Dialog title="Confirm selected messages" close={() => setReview(undefined)}>
              <div className="stack">
                <p>
                  {live
                    ? live + ' selected messages will be eligible for live delivery.'
                    : 'No selected channel is enabled. These approvals cannot send messages.'}
                </p>
                {review.drafts.map((d) => (
                  <div className="inset stack tight" key={d.id}>
                    <div className="between wrap">
                      <strong>{d.name}</strong>
                      <Badge value={canSend(d) ? 'needs_answer' : 'idle'}>
                        {canSend(d) ? 'Live delivery' : 'Off'}
                      </Badge>
                    </div>
                    <Payload item={d} />
                  </div>
                ))}
                <Alert error={action.error} />
                {changed && (
                  <p className="notice">
                    A selection or delivery permission changed. Close and review the updated drafts.
                  </p>
                )}
                <button className="primary" disabled={action.busy || changed} onClick={approval}>
                  {live ? 'Approve and queue' : 'Approve'} {review.drafts.length} selected
                </button>
              </div>
            </Dialog>
          )}
        </>
      )}
    </>
  )
}

function Payload({ item: d }: { item: Draft }) {
  return (
    <>
      <div className="address">
        {label(d.channel)} · {pretty(d.action)} ·{' '}
        {d.channel === 'email' ? d.recipient : <LinkOut url={d.recipient}>{d.recipient}</LinkOut>}
      </div>
      {d.subject && <strong>{d.subject}</strong>}
      <p className="prose body-copy">{d.body}</p>
      {d.attachments.map((a) => (
        <div key={a.id} className="stack tight">
          {a.available ? (
            <FileLink id={a.id} name={a.name || 'Attachment'} />
          ) : (
            <p role="alert">Attachment unavailable</p>
          )}
          <small>{a.digest}</small>
        </div>
      ))}
    </>
  )
}

function ResearchEvidence({ sources, routes }: { sources: Draft['evidence']; routes: Draft['routes'] }) {
  return (
    <details>
      <summary>Evidence and verified routes</summary>
      <div className="stack">
        {sources.map((s, i) => (
          <div key={i}>
            <LinkOut url={s.url}>{s.topic}</LinkOut>
            <p>{s.excerpt}</p>
          </div>
        ))}
        {routes.map((r, i) => (
          <div key={i}>
            <LinkOut url={r.evidence_url}>{label(r.channel)}</LinkOut>
            <p>{r.observation}</p>
          </div>
        ))}
      </div>
    </details>
  )
}

function DraftCard({
  item,
  documents,
  checked,
  toggle,
}: {
  item: Draft
  documents: Documents
  checked: boolean
  toggle: () => void
}) {
  const { inspect } = useApp()
  const [mode, setMode] = useState<'read' | 'edit' | 'conversation' | 'resolve' | 'decline'>('read')
  const action = useAction()
  const outstanding = item.delivery.find((d) => d.state === 'uncertain')
  const reserved = item.delivery.some((d) => d.state === 'reserved' && d.created + 300 > Date.now() / 1000)
  const editable = !item.opted_out && !outstanding && !reserved && ['review', 'approved'].includes(item.state)
  const job = item.job_id
  const close = () => setMode('read')
  return (
    <article className={'panel draft stack' + (checked ? ' selected' : '')}>
      <header className="between wrap">
        <div className="inline">
          {item.selectable && (
            <input type="checkbox" aria-label={'Select ' + item.name} checked={checked} onChange={toggle} />
          )}
          <Avatar name={item.name} />
          <div>
            <h3>{item.name}</h3>
            <small>
              {[item.company, item.relationship && pretty(item.relationship)].filter(Boolean).join(' · ')}
            </small>
          </div>
        </div>
        <Badge value={outstanding ? 'uncertain' : reserved ? 'reserved' : item.state} />
      </header>
      {job && (
        <button className="text" onClick={() => inspect(job)}>
          {item.title || 'View related application'}
        </button>
      )}
      {mode === 'edit' && editable ? (
        <Edit item={item} documents={documents} close={close} />
      ) : (
        <Payload item={item} />
      )}
      {item.opted_out && <p className="notice">This contact requested no further outreach.</p>}
      {item.state === 'approved' && !item.approval_valid && (
        <p className="notice">This approval is stale. Edit and review the current draft.</p>
      )}
      <ResearchEvidence sources={item.evidence} routes={item.routes} />
      {mode !== 'edit' && (
        <div className="between wrap">
          <button className="text" onClick={() => setMode('conversation')}>
            <MessagesSquare size={15} />
            Conversation
          </button>
          <div className="inline wrap">
            {outstanding && <button onClick={() => setMode('resolve')}>Verify delivery</button>}
            {editable && (
              <>
                <button className="quiet" disabled={action.busy} onClick={() => setMode('decline')}>
                  Decline
                </button>
                <button onClick={() => setMode('edit')}>
                  <PencilLine size={14} />
                  Edit
                </button>
              </>
            )}
            {!item.opted_out && item.state === 'sent' && item.action !== 'connection_request' && (
              <span className="muted">Ask Dot to draft a follow-up.</span>
            )}
          </div>
        </div>
      )}
      <Alert error={action.error} />
      {mode === 'decline' && (
        <Dialog title="Decline this draft?" close={close}>
          <div className="stack">
            <p>
              The draft for <strong>{item.name}</strong> will close without sending.
            </p>
            {!editable && <p role="alert">The draft changed. Close and review the latest version.</p>}
            <Alert error={action.error} />
            <div className="inline wrap actions">
              <button disabled={action.busy} onClick={close}>
                Keep draft
              </button>
              <button
                className="danger"
                disabled={action.busy || !editable}
                onClick={async () => {
                  if (
                    await action.submit(
                      'decline_outreach',
                      { draft_id: item.id, expected_digest: item.digest },
                      'Draft declined',
                    )
                  )
                    close()
                }}
              >
                Decline draft
              </button>
            </div>
          </div>
        </Dialog>
      )}
      {mode === 'conversation' && (
        <Dialog title={item.name} close={close}>
          <Conversation id={item.conversation_id} />
        </Dialog>
      )}
      {mode === 'resolve' && outstanding && (
        <Dialog title="Reconcile delivery" close={close}>
          <Resolve item={item} attemptId={outstanding.id} close={close} />
        </Dialog>
      )}
    </article>
  )
}

function Edit({ item, documents, close }: { item: Draft; documents: Documents; close: () => void }) {
  const action = useAction()
  const initial = item.routes.findIndex((x) => x.channel === item.channel && x.recipient === item.recipient)
  const [index, change] = useState(initial)
  const [docs, setDocs] = useState(item.attachments.map((a) => a.id))
  const [body, setBody] = useState(item.body)
  const [subject, setSubject] = useState(item.subject)
  const route = item.routes[index]
  const email = route.channel === 'email'
  const connection = route.channel === 'linkedin_connection'
  return (
    <form
      className="stack inset"
      onSubmit={async (e) => {
        e.preventDefault()
        if (
          await action.submit(
            'edit_outreach',
            {
              draft_id: item.id,
              expected_digest: item.digest,
              body,
              subject: email ? subject : '',
              channel: route.channel,
              recipient: route.recipient,
              document_ids: email ? docs : [],
            },
            'Draft saved for fresh review',
          )
        )
          close()
      }}
    >
      <label>
        Verified route
        <select
          value={index}
          disabled={item.action === 'followup'}
          onChange={(e) => change(Number(e.target.value))}
        >
          {item.routes.map((route, i) => (
            <option key={i} value={i}>
              {label(route.channel)} · {route.recipient}
            </option>
          ))}
        </select>
      </label>
      {email && (
        <label>
          Subject
          <input value={subject} onChange={(e) => setSubject(e.target.value)} required maxLength={250} />
        </label>
      )}
      <label>
        Message
        <textarea
          value={body}
          onChange={(e) => setBody(e.target.value)}
          required
          maxLength={connection ? 190 : 10000}
          rows={6}
        />
      </label>
      {connection && <small>{body.length} / 190 characters</small>}
      {email && (
        <fieldset className="stack tight">
          <legend>Approved attachments</legend>
          {!documents.length && <p>No approved documents.</p>}
          {documents.map((doc) => (
            <label className="check" key={doc.id}>
              <input
                type="checkbox"
                checked={docs.includes(doc.id)}
                onChange={(e) =>
                  setDocs(e.target.checked ? [...docs, doc.id] : docs.filter((x) => x !== doc.id))
                }
              />
              {doc.name}
            </label>
          ))}
          {docs.some((id) => !documents.some((d) => d.id === id)) && (
            <button
              type="button"
              onClick={() => setDocs(docs.filter((id) => documents.some((d) => d.id === id)))}
            >
              Remove unavailable attachments
            </button>
          )}
        </fieldset>
      )}
      <p>Changing this message clears its previous approval.</p>
      <Alert error={action.error} />
      <div className="actions">
        <button type="button" onClick={close}>
          Cancel
        </button>
        <button className="primary" disabled={action.busy}>
          Save draft
        </button>
      </div>
    </form>
  )
}

function Conversation({ id }: { id: string }) {
  const { data, error } = useQuery('get_networking_conversations', conversation, { conversation_id: id })
  if (!data?.length) return <Loading error={error} />
  const { messages, replies } = data[0]
  const items = [
    ...messages.map((m) => ({
      at: m.delivery.find((d) => d.state === 'sent')?.created ?? m.created,
      id: m.id,
      title: pretty(m.state) + ' · ' + label(m.channel),
      body: m.body,
    })),
    ...replies.map((r) => ({ at: r.received, id: r.id, title: r.sender, body: r.body || r.subject })),
  ].sort((a, b) => a.at - b.at)
  return (
    <div className="stack">
      {items.map((i) => (
        <div key={i.id} className="inset stack tight">
          <h3>{i.title}</h3>
          <small>{dateLabel(i.at)}</small>
          <p className="prose">{i.body}</p>
        </div>
      ))}
    </div>
  )
}

function Resolve({ item, attemptId, close }: { item: Draft; attemptId: string; close: () => void }) {
  const [result, setResult] = useState('')
  const action = useAction()
  return (
    <form
      className="stack"
      onSubmit={async (e) => {
        e.preventDefault()
        const values = Object.fromEntries(new FormData(e.currentTarget))
        if (
          await action.submit(
            'resolve_outreach',
            { ...values, dispatcher_stopped: true, attempt_id: attemptId },
            'Delivery updated',
          )
        )
          close()
      }}
    >
      <p>
        Check the exact recipient and message with the provider. Leave the result unresolved if confirmation
        is missing.
      </p>
      <label>
        Provider result
        <select value={result} name="outcome" required onChange={(e) => setResult(e.target.value)}>
          <option value="">Choose a verified result</option>
          <option value="sent">Sent</option>
          <option value="not_sent">Confirmed not sent</option>
        </select>
      </label>
      {result === 'sent' && item.channel === 'email' && (
        <>
          <label>
            Gmail thread ID
            <input name="thread_id" required />
          </label>
          <label>
            Original Message-ID header
            <input name="internet_message_id" required />
          </label>
        </>
      )}
      <label>
        {result === 'sent' ? 'Provider message ID' : 'Positive evidence of nondelivery'}
        <input name="proof" required minLength={8} />
      </label>
      <label className="check">
        <input type="checkbox" required />
        The dispatcher has stopped.
      </label>
      <Alert error={action.error} />
      <button className="primary" disabled={action.busy}>
        Record verified outcome
      </button>
    </form>
  )
}

const started = z.object({ id: text })

function researchStatus(s: z.infer<typeof session>) {
  return s.status === 'exhausted' && s.limit_reasons.includes('time_limit') ? 'Timed out' : pretty(s.status)
}

function Research() {
  const [selected, select] = useState('')
  const { data, error } = useQuery('get_networking_targets', sessions)
  const { go, status } = useApp()
  const action = useAction()
  if (!data) return <Loading error={error} />
  const id = selected || data[0]?.id
  return (
    <>
      <div className="inline wrap">
        <button
          className="primary"
          disabled={status.paused || action.busy}
          onClick={() =>
            void action.run(async () => {
              select((await read('start_daily_networking', started)).id)
            }, 'Today’s research session opened')
          }
        >
          <Plus size={16} />
          Daily research
        </button>
        <button
          disabled={status.paused || action.busy}
          onClick={() =>
            void action.run(async () => {
              select((await read('start_networking_search', started, { trigger: crypto.randomUUID() })).id)
            }, 'Extra research session queued for Dot')
          }
        >
          <Plus size={16} />
          Extra session
        </button>
        <button onClick={() => go('Applications', 'held')}>View holds</button>
        <button onClick={() => go('Settings', 'networking')}>Criteria</button>
      </div>
      <small>
        Daily research opens today’s session. Extra session queues another. Dot runs the searches.
      </small>
      {!!data.length && (
        <div className="inline wrap">
          <select
            className="stretch"
            aria-label="Research session"
            value={id}
            onChange={(e) => select(e.target.value)}
          >
            {data.map((x) => (
              <option value={x.id} key={x.id}>
                {x.job_id ? 'Opening' : 'Proactive'} · {dateLabel(x.created)} · {x.ready}/{x.target} ·{' '}
                {researchStatus(x)}
              </option>
            ))}
          </select>
        </div>
      )}
      <Alert error={action.error} />
      {id ? (
        <Prospects key={id} id={id} />
      ) : (
        <div className="panel">
          <Empty title="No research sessions" icon={Users}>
            <p>Set your networking criteria, then start today’s research to queue work for Dot.</p>
          </Empty>
        </div>
      )}
    </>
  )
}

function Prospects({ id }: { id: string }) {
  const { inspect } = useApp()
  const [offset, move] = useState(0)
  const { data: s, error } = useQuery('get_networking_targets', candidates, {
    search_id: id,
    offset,
    limit: pageSize,
  })
  if (!s) return <Loading error={error} />
  const job = s.criteria.job
  const jobId = s.job_id
  const losses = Object.entries(s.losses).filter(([, n]) => n > 0)
  return (
    <>
      <section className="panel pad stack">
        <div className="between wrap">
          <h2>{job ? job.title + ' · ' + job.company : 'Proactive networking'}</h2>
          <Badge value={s.status}>{researchStatus(s)}</Badge>
        </div>
        <div className="facts">
          <div>
            <small>Prospects found</small>
            <strong>{s.found}</strong>
          </div>
          <div>
            <small>Ready / target</small>
            <strong>
              {s.ready} / {s.target}
            </strong>
          </div>
          <div>
            <small>Searches used</small>
            <strong>
              {s.queries_completed} / {s.search_limit}
            </strong>
          </div>
        </div>
        {jobId && (
          <button className="text" onClick={() => inspect(jobId)}>
            Open application
          </button>
        )}
        {s.status === 'searching' && <p>Research is queued for Dot until {dateLabel(s.deadline)}.</p>}
        {!!s.limit_reasons.length && s.shortfall > 0 && (
          <p className="notice">
            {s.shortfall} short of target ·{' '}
            {s.limit_reasons.includes('time_limit') && s.queries_completed === 0
              ? 'No queries were completed before the time limit.'
              : s.limit_reasons.map(pretty).join(', ')}
          </p>
        )}
        {!!losses.length && (
          <div className="inline wrap">
            {losses.map(([key, n]) => (
              <Badge key={key} value="neutral">
                {label(key)} · {n}
              </Badge>
            ))}
          </div>
        )}
        {!!s.next_queries.length && (
          <details>
            <summary>Next queries</summary>
            <ul>
              {s.next_queries.map((q) => (
                <li key={q.id}>{q.terms}</li>
              ))}
            </ul>
          </details>
        )}
      </section>
      {!s.candidates.length ? (
        <Empty title="No prospects recorded" icon={FileSearch} />
      ) : (
        <section className="panel">
          {s.candidates.map((c) => (
            <div key={c.id} className="prospect">
              <div className="between wrap">
                <div className="person">
                  <Avatar name={c.name || '?'} />
                  <div>
                    <strong>{c.name || 'Unverified contact'}</strong>
                    <small>{[c.company, pretty(c.relationship)].filter(Boolean).join(' · ')}</small>
                  </div>
                </div>
                <div className="inline">
                  <small>Fit {c.score}</small>
                  <Badge value={c.draft_state || c.status} />
                </div>
              </div>
              <ResearchEvidence sources={c.evidence} routes={c.routes} />
              {c.linkedin_check && c.routes.length === 0 && (
                <small>
                  {c.linkedin_check.status === 'inspected'
                    ? 'LinkedIn profile checked'
                    : c.linkedin_check.status === 'profile_not_found'
                      ? 'LinkedIn profile not found'
                      : 'LinkedIn check unavailable'}
                  {c.linkedin_check.reason && ` · ${c.linkedin_check.reason}`}
                </small>
              )}
            </div>
          ))}
          <Pager offset={offset} total={s.found} size={pageSize} move={move} />
        </section>
      )}
    </>
  )
}
