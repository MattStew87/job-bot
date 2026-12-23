import { useDeferredValue, useState } from 'react'
import { z } from 'zod'
import { dateLabel, pretty } from './client'
import { Alert, Badge, Empty, FileLink, Find, Loading, Pager, useAction, useApp, useQuery } from './ui'

const text = z.string(),
  num = z.number()
const actions = z.enum(['save_answer', 'use_evidence', 'apply_preference'])
const record = z.object({
  legacy_id: text,
  digest: text,
  state: text,
  entity_id: text.nullable(),
  action: actions.nullable(),
  details: z.record(text, text),
})
const page = z.object({
  items: z.array(record),
  total: num,
  categories: z.record(text, num),
  latest: z
    .object({
      at: num,
      backup: text,
      report: z.object({ notices: z.record(text, num), export_warnings: num }),
    })
    .nullable(),
})
const actionLabel = {
  save_answer: 'Save as a reusable answer',
  use_evidence: 'Allow as supporting evidence',
  apply_preference: 'Use this preference',
}
const size = 15

export function ImportedHistory() {
  const [category, choose] = useState('answers')
  const [search, find] = useState('')
  const [offset, move] = useState(0)
  const { data, error } = useQuery(
    'imported_records',
    page,
    { category, search: useDeferredValue(search), limit: size, offset },
    false,
  )
  if (data && !data.latest)
    return (
      <Empty title="No imported history">
        <p>Use a private Career Desk export and preview it from a terminal before importing.</p>
        <code>.\.venv\Scripts\python.exe -m jobbot migrate $export</code>
      </Empty>
    )
  const last = data?.latest
  return (
    <>
      <p>
        Review each item before reuse. Saving an imported answer, evidence or a preference turns off
        application permission. Review PDFs and sources in their own settings.
      </p>
      <div className="inline wrap">
        <select
          aria-label="Record type"
          value={category}
          onChange={(e) => {
            choose(e.target.value)
            move(0)
            find('')
          }}
        >
          {Object.entries({ answers: 0, [category]: 0, ...data?.categories }).map(([name, count]) => (
            <option key={name} value={name}>
              {pretty(name)}
              {data ? ' · ' + count : ''}
            </option>
          ))}
        </select>
        <Find
          label="Search imported records"
          value={search}
          onChange={(s) => {
            find(s)
            move(0)
          }}
        />
      </div>
      {!data || !last ? (
        <Loading error={error} />
      ) : (
        <>
          <details className="inset">
            <summary>Import report · {dateLabel(last.at)}</summary>
            <p>Backup before the last import · {last.backup}</p>
            {!!last.report.export_warnings && (
              <p>{last.report.export_warnings} warnings in the private export.</p>
            )}
            {Object.entries(last.report.notices).map(([name, count]) => (
              <p key={name}>
                {pretty(name)} · {count}
              </p>
            ))}
          </details>
          {!data.items.length && <Empty title="No matching records" />}
          {data.items.map((item) => (
            <Review key={item.digest} item={item} category={category} />
          ))}
          <Pager offset={offset} size={size} total={data.total} move={move} />
        </>
      )}
    </>
  )
}

function Review({ item, category }: { item: z.infer<typeof record>; category: string }) {
  const { inspect, go } = useApp()
  const action = useAction()
  const { details: d, entity_id: id } = item
  const title =
    d.prompt || d.title || d.name || d.company || d.key || d.category || d.kind || d.status || item.legacy_id
  const job = id && ['jobs', 'applications', 'evidence', 'interviews'].includes(category) ? id : null
  return (
    <details>
      <summary>
        {title} <Badge value={item.state} />
      </summary>
      <div className="stack tight">
        {Object.entries(d).map(([name, value]) => (
          <div key={name}>
            <small>{pretty(name)}</small>
            <p className="prose">{value}</p>
          </div>
        ))}
        <small>Career Desk ID · {item.legacy_id}</small>
        {job && <button onClick={() => inspect(job)}>View application</button>}
        {category === 'documents' && id && (
          <div className="inline wrap">
            <FileLink id={id} name={d.name || 'Download PDF'} />
            <button onClick={() => go('Settings', 'documents')}>Review document</button>
          </div>
        )}
        {category === 'sources' && id && (
          <button onClick={() => go('Settings', 'sources')}>Review sources</button>
        )}
        {item.action && (
          <button
            disabled={action.busy}
            onClick={() => {
              if (
                item.action &&
                window.confirm(actionLabel[item.action] + '? Review the value and scope above.')
              ) {
                void action.submit(
                  'accept_record',
                  { category, legacy_id: item.legacy_id, digest: item.digest },
                  'Reviewed record saved',
                )
              }
            }}
          >
            {actionLabel[item.action]}
          </button>
        )}
        <Alert error={action.error} />
      </div>
    </details>
  )
}
