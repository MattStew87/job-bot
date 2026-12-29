import { useDeferredValue, useState, type ReactNode } from 'react'
import { Check, FileText, PencilLine, Plus, X } from 'lucide-react'
import { z } from 'zod'
import { call, dateLabel, docSchema, pretty } from './client'
import { Alert, Badge, Empty, FileLink, Find, Loading, useAction, useApp, useQuery } from './ui'

const str = z.string(),
  num = z.number(),
  flag = z.boolean(),
  tags = z.array(str),
  entry = z.record(str, str),
  tenure = z.record(str, num)
const profile = z.object({
  name: str,
  email: str,
  phone: str,
  location: str,
  country: str,
  state: str,
  links: entry,
  skills: tags,
  missing_skills: tags,
  years_professional: num.nullable(),
  years_coding: num.nullable(),
  tool_years: tenure,
  professional_tool_years: tenure,
  production_tool_years: tenure,
  employment: z.array(entry),
  projects: z.array(entry),
  authorized: flag.nullable(),
  needs_sponsorship: flag.nullable(),
  reuse_work_status: flag,
  us_citizen: flag.nullable(),
  clearance: str.nullable(),
  can_obtain_clearance: flag.nullable(),
})
const preferences = z.object({
  roles: tags,
  excluded_title_terms: tags,
  search_notes: str,
  locations: tags,
  arrangements: tags,
  min_salary: num.nullable(),
  apply_with_missing_terms: flag,
  max_required_years: num.nullable(),
  excluded_companies: tags,
  employer_daily_limit: num,
  employer_total_limit: num,
  priority_companies: tags,
  referral_companies: tags,
  hold_score: num,
  daily_target: num,
  min_score: num,
  max_sources: num,
  max_grades: num,
  workers: num,
  browser_hosts: tags,
  dot_hosts: tags,
  approved_hosts: tags,
})
const settings = z.object({
  profile,
  preferences,
  documents: z.array(docSchema),
  resume: str.nullable(),
  resume_tracks: z.object({ ai: str, general: str }).nullish(),
})
const networking = z.object({
  schools: tags,
  affiliations: tags,
  technical_fields: tags,
  job_families: tags,
  company_priorities: tags,
  hiring_managers: tags,
  professional_interests: tags,
  target: num,
  job_target: num,
  search_limit: num,
  candidate_limit: num,
  time_limit: num,
  fit_threshold: num,
  hunter_proactive: flag,
})
const knowledge = z.array(
  z.object({
    id: str,
    prompt: str,
    answer: str,
    origin: str,
    scope: str,
    active: num,
    revision: num,
    created: num,
  }),
)

export function lines(text: string) {
  return Array.from(
    new Set(
      text
        .split('\n')
        .map((x) => x.trim())
        .filter(Boolean),
    ),
  )
}

function pairs(text: string, numbers: false): Record<string, string>
function pairs(text: string, numbers: true): Record<string, number>
function pairs(text: string, numbers: boolean) {
  const result = new Map<string, string | number>()
  for (const line of lines(text)) {
    const at = line.indexOf('=')
    const key = line.slice(0, at).trim()
    const value = line.slice(at + 1).trim()
    if (at <= 0 || !key || !value || result.has(key))
      throw new Error('Use one unique label = value per line.')
    if (numbers && (!Number.isFinite(+value) || +value < 0 || +value > 120))
      throw new Error('Enter years as numbers between 0 and 120.')
    result.set(key, numbers ? +value : value)
  }
  return Object.fromEntries(result)
}

function formatPairs(items: Record<string, string | number>) {
  return Object.entries(items)
    .map(([k, v]) => k + ' = ' + v)
    .join('\n')
}

export function Form({
  children,
  save,
  button = 'Save changes',
  note,
}: {
  children: ReactNode
  save: (f: FormData) => { name: string; body: object }
  button?: string
  note?: string
}) {
  const action = useAction()
  const [dirty, setDirty] = useState(false)
  return (
    <form
      className="stack"
      onChange={() => setDirty(true)}
      onSubmit={async (e) => {
        e.preventDefault()
        const data = new FormData(e.currentTarget)
        const ok = await action.run(async () => {
          const request = save(data)
          await call(request.name, request.body)
        }, 'Changes saved')
        if (ok) setDirty(false)
      }}
    >
      {children}
      <Alert error={action.error} />
      <div className="savebar between wrap">
        <small>{dirty ? 'Unsaved changes' : note}</small>
        <button className="primary" disabled={action.busy}>
          {button}
        </button>
      </div>
    </form>
  )
}

export function field(form: FormData, name: string) {
  return String(form.get(name) || '').trim()
}
export function numberValue(form: FormData, name: string) {
  const value = field(form, name)
  return value === '' ? null : Number(value)
}
export function multiple(form: FormData, name: string) {
  return lines(field(form, name))
}
function optional(form: FormData, name: string) {
  const value = field(form, name)
  return value === '' ? null : value === 'yes'
}

export function NumberInput({
  name,
  title,
  value,
  min = 0,
  max,
  step = 1,
  optional = false,
}: {
  name: string
  title: string
  value: number | null
  min?: number
  max?: number
  step?: number
  optional?: boolean
}) {
  return (
    <label>
      {title}
      <input
        name={name}
        type="number"
        min={min}
        max={max}
        step={step}
        required={!optional}
        defaultValue={value ?? ''}
      />
    </label>
  )
}
function List({
  name,
  title,
  values,
  example,
}: {
  name: string
  title: string
  values: string[]
  example?: string
}) {
  return (
    <label>
      {title}
      <textarea
        rows={3}
        name={name}
        defaultValue={values.join('\n')}
        placeholder={example || 'One per line'}
      />
    </label>
  )
}
function TriState({ name, title, value }: { name: string; title: string; value: boolean | null }) {
  return (
    <label>
      {title}
      <select name={name} defaultValue={value === null ? '' : value ? 'yes' : 'no'}>
        <option value="">Unknown</option>
        <option value="yes">Yes</option>
        <option value="no">No</option>
      </select>
    </label>
  )
}

type HistoryItem = z.infer<typeof entry>
function HistoryEditor({
  value,
  change,
  jobs,
}: {
  value: HistoryItem[]
  change: (v: HistoryItem[]) => void
  jobs: boolean
}) {
  const blank: HistoryItem = jobs
    ? { role: '', employer: '', dates: '', duration: '', work: '' }
    : { title: '', dates: '', work: '' }
  return (
    <div className="stack">
      <h3>{jobs ? 'Employment history' : 'Projects'}</h3>
      {value.map((row, i) => (
        <div className="stack inset" key={i}>
          <div className="between">
            <strong>
              {jobs ? 'Position' : 'Project'} {i + 1}
            </strong>
            <button type="button" className="quiet" onClick={() => change(value.filter((_, j) => i !== j))}>
              <X size={14} />
              Remove
            </button>
          </div>
          <div className="form-grid">
            {Object.entries({ ...blank, ...row }).map(([key, v]) => {
              const update = (x: string) =>
                change(value.map((old, j) => (j === i ? { ...old, [key]: x } : old)))
              return (
                <label className={key === 'work' ? 'wide' : ''} key={key}>
                  {key === 'work' ? 'What you did' : pretty(key)}
                  {key === 'work' ? (
                    <textarea rows={4} value={v} onChange={(e) => update(e.target.value)} />
                  ) : (
                    <input
                      value={v}
                      onChange={(e) => update(e.target.value)}
                      placeholder={
                        key === 'duration'
                          ? 'e.g. 18 months'
                          : key === 'dates'
                            ? 'Start and end, or present'
                            : ''
                      }
                    />
                  )}
                </label>
              )
            })}
          </div>
        </div>
      ))}
      <button type="button" onClick={() => change([...value, blank])}>
        <Plus size={15} />
        Add {jobs ? 'position' : 'project'}
      </button>
    </div>
  )
}

function ProfileForm({ item: p }: { item: z.infer<typeof profile> }) {
  const [employment, setEmployment] = useState(p.employment)
  const [projects, setProjects] = useState(p.projects)
  return (
    <Form
      button="Save profile"
      note="Changes turn off application permission."
      save={(f) => ({
        name: 'save_profile',
        body: {
          profile: {
            name: field(f, 'name'),
            email: field(f, 'email'),
            phone: field(f, 'phone'),
            location: field(f, 'location'),
            country: field(f, 'country'),
            state: field(f, 'state'),
            skills: multiple(f, 'skills'),
            missing_skills: multiple(f, 'missing_skills'),
            links: pairs(field(f, 'links'), false),
            tool_years: pairs(field(f, 'tool_years'), true),
            professional_tool_years: pairs(field(f, 'professional_tool_years'), true),
            production_tool_years: pairs(field(f, 'production_tool_years'), true),
            years_professional: numberValue(f, 'years_professional'),
            years_coding: numberValue(f, 'years_coding'),
            authorized: optional(f, 'authorized'),
            needs_sponsorship: optional(f, 'needs_sponsorship'),
            us_citizen: optional(f, 'us_citizen'),
            can_obtain_clearance: optional(f, 'can_obtain_clearance'),
            clearance: field(f, 'clearance') || null,
            reuse_work_status: f.has('reuse_work_status'),
            employment,
            projects,
          },
        },
      })}
    >
      <p>
        Store only confirmed details. Leave unknown values blank. Changes require fresh application
        permission.
      </p>
      <div className="form-grid">
        <label>
          Full name
          <input name="name" defaultValue={p.name} />
        </label>
        <label>
          Email
          <input type="email" name="email" defaultValue={p.email} />
        </label>
        <label>
          Phone
          <input type="tel" name="phone" defaultValue={p.phone} />
        </label>
        <label>
          Current location
          <input name="location" defaultValue={p.location} />
        </label>
        <label>
          State or province
          <input name="state" defaultValue={p.state} />
        </label>
        <label>
          Country
          <input name="country" defaultValue={p.country} />
        </label>
        <label className="wide">
          Professional links
          <textarea
            name="links"
            defaultValue={formatPairs(p.links)}
            placeholder="Portfolio = https://example.test"
          />
        </label>
      </div>
      <h3>Skills and experience</h3>
      <div className="form-grid">
        <List name="skills" title="Confirmed skills" values={p.skills} />
        <List name="missing_skills" title="Skills you do not have" values={p.missing_skills} />
        <NumberInput
          name="years_professional"
          title="Professional years"
          value={p.years_professional}
          optional
          max={120}
          step={0.01}
        />
        <NumberInput
          name="years_coding"
          title="Coding years including projects"
          value={p.years_coding}
          optional
          max={120}
          step={0.01}
        />
        <label>
          Professional years per tool
          <textarea
            name="professional_tool_years"
            defaultValue={formatPairs(p.professional_tool_years)}
            placeholder="Python = 2"
          />
        </label>
        <label>
          Production years per tool
          <textarea
            name="production_tool_years"
            defaultValue={formatPairs(p.production_tool_years)}
            placeholder="Python = 1"
          />
        </label>
        <label>
          All years per tool
          <textarea name="tool_years" defaultValue={formatPairs(p.tool_years)} placeholder="Python = 4" />
        </label>
      </div>
      <p>
        Use one tool = years entry per line. Count work on live systems as part of professional time. Include
        all paid work and projects in the total. Leave unknown values blank.
      </p>
      <HistoryEditor jobs value={employment} change={setEmployment} />
      <HistoryEditor jobs={false} value={projects} change={setProjects} />
      <details>
        <summary>Work authorization and clearance</summary>
        <div className="form-grid">
          <TriState name="authorized" title="Authorized to work in the US" value={p.authorized} />
          <TriState name="needs_sponsorship" title="Requires sponsorship" value={p.needs_sponsorship} />
          <TriState name="us_citizen" title="US citizen" value={p.us_citizen} />
          <TriState
            name="can_obtain_clearance"
            title="Able to obtain clearance"
            value={p.can_obtain_clearance}
          />
          <label>
            Current clearance
            <input name="clearance" defaultValue={p.clearance || ''} />
          </label>
          <label className="check wide">
            <input type="checkbox" name="reuse_work_status" defaultChecked={p.reuse_work_status} />
            Reuse confirmed US authorization and sponsorship for exact standard questions
          </label>
        </div>
      </details>
    </Form>
  )
}

function Preferences({ item: p }: { item: z.infer<typeof preferences> }) {
  const { status } = useApp()
  return (
    <Form
      button="Save preferences"
      save={(f) => ({
        name: 'save_preferences',
        body: {
          preferences: {
            roles: multiple(f, 'roles'),
            excluded_title_terms: multiple(f, 'excluded_title_terms'),
            search_notes: field(f, 'search_notes'),
            locations: multiple(f, 'locations'),
            arrangements: f.getAll('arrangements'),
            min_salary: numberValue(f, 'min_salary'),
            max_required_years: numberValue(f, 'max_required_years'),
            excluded_companies: multiple(f, 'excluded_companies'),
            apply_with_missing_terms: f.has('apply_with_missing_terms'),
            employer_daily_limit: numberValue(f, 'employer_daily_limit'),
            employer_total_limit: numberValue(f, 'employer_total_limit'),
            priority_companies: multiple(f, 'priority_companies'),
            referral_companies: multiple(f, 'referral_companies'),
            hold_score: status.guided ? 80 : numberValue(f, 'hold_score'),
            daily_target: numberValue(f, 'daily_target'),
            min_score: numberValue(f, 'min_score'),
            max_sources: status.guided ? p.max_sources : numberValue(f, 'max_sources'),
            max_grades: status.guided ? p.max_grades : numberValue(f, 'max_grades'),
            workers: numberValue(f, 'workers'),
            browser_hosts: multiple(f, 'browser_hosts'),
            dot_hosts: multiple(f, 'dot_hosts'),
            approved_hosts: multiple(f, 'approved_hosts'),
          },
        },
      })}
    >
      <p>
        List roles in order of preference. Use one entry per line. Changing these settings turns off
        application permission.
      </p>
      <div className="form-grid">
        <List title="Target roles" name="roles" values={p.roles} example="One role per line" />
        <List title="Locations" name="locations" values={p.locations} example="One city and state per line" />
        <fieldset className="wide inline wrap">
          <legend>Work arrangements</legend>
          {['remote', 'hybrid', 'onsite'].map((x) => (
            <label className="check" key={x}>
              <input
                type="checkbox"
                name="arrangements"
                value={x}
                defaultChecked={p.arrangements.includes(x)}
              />
              {pretty(x)}
            </label>
          ))}
        </fieldset>
        <NumberInput optional title="Minimum annual base pay (USD)" name="min_salary" value={p.min_salary} />
        <NumberInput
          optional
          title="Maximum required experience (years)"
          name="max_required_years"
          value={p.max_required_years}
          max={120}
          step={0.1}
        />
        <label className="check wide">
          <input
            type="checkbox"
            defaultChecked={p.apply_with_missing_terms}
            name="apply_with_missing_terms"
          />
          Allow matching when pay or work terms are missing
        </label>
        <NumberInput
          name="daily_target"
          title="Daily application target"
          value={p.daily_target}
          min={1}
          max={200}
        />
        <NumberInput name="min_score" title="Minimum match score" value={p.min_score} max={100} />
        <NumberInput
          name="employer_daily_limit"
          title="Per employer each day"
          value={p.employer_daily_limit}
          min={1}
          max={100}
        />
        <NumberInput
          name="employer_total_limit"
          title="Per employer overall"
          value={p.employer_total_limit}
          min={1}
          max={1000}
        />
        <List title="Excluded companies" name="excluded_companies" values={p.excluded_companies} />
      </div>
      <details>
        <summary>Title exclusions and search notes</summary>
        <List
          title="Skip titles containing"
          name="excluded_title_terms"
          values={p.excluded_title_terms}
          example="One word or phrase per line"
        />
        <label>
          Notes for Dot’s career-site searches
          <textarea name="search_notes" rows={5} maxLength={5000} defaultValue={p.search_notes} />
        </label>
      </details>
      <details>
        <summary>Networking holds</summary>
        <p>
          {status.guided
            ? 'Wait for a credible referral only at 80 or higher. Release each hold yourself.'
            : 'Hold every eligible referral opportunity. For priority employers, also require the minimum score below. Holds need explicit release.'}
        </p>
        <div className="form-grid">
          <List title="Priority employers" name="priority_companies" values={p.priority_companies} />
          <List
            title="Employers with a referral route"
            name="referral_companies"
            values={p.referral_companies}
          />
          {!status.guided && (
            <NumberInput name="hold_score" title="Priority hold score" value={p.hold_score} max={100} />
          )}
        </div>
      </details>
      <details>
        <summary>Application destinations and browser routing</summary>
        <p>
          Enter exact permitted hosts, one per line. Playwright tries supported Greenhouse, Lever and Ashby
          postings first. Dot handles interactive forms and any site you assign to it. Applying requires
          separate permission.
        </p>
        <div className="form-grid">
          <List title="Permitted application hosts" name="approved_hosts" values={p.approved_hosts} />
          <List title="Additional Playwright hosts" name="browser_hosts" values={p.browser_hosts} />
          <List title="Prefer Dot" name="dot_hosts" values={p.dot_hosts} />
        </div>
      </details>
      <details>
        <summary>Search resources</summary>
        {status.guided && (
          <p>
            Job Bot screens every enabled source. Codex reviews promising jobs in small batches until the
            shortlist fills or the candidates run out.
          </p>
        )}
        <div className="form-grid">
          {!status.guided && (
            <>
              <NumberInput
                name="max_sources"
                title="Sources per day"
                value={p.max_sources}
                min={1}
                max={250}
              />
              <NumberInput
                name="max_grades"
                title="Daily grading limit"
                value={p.max_grades}
                min={1}
                max={5000}
              />
            </>
          )}
          <NumberInput name="workers" title="Parallel workers" value={p.workers} min={1} max={8} />
        </div>
      </details>
    </Form>
  )
}

export function ResearchSettings() {
  const { data: p, error } = useQuery('networking_settings', networking, {}, false)
  if (!p) return <Loading error={error} />
  return (
    <Form
      button="Save research settings"
      save={(f) => ({
        name: 'save_networking',
        body: {
          networking: {
            schools: multiple(f, 'schools'),
            affiliations: multiple(f, 'affiliations'),
            technical_fields: multiple(f, 'technical_fields'),
            job_families: multiple(f, 'job_families'),
            company_priorities: multiple(f, 'company_priorities'),
            hiring_managers: multiple(f, 'hiring_managers'),
            professional_interests: multiple(f, 'professional_interests'),
            target: numberValue(f, 'target'),
            job_target: numberValue(f, 'job_target'),
            search_limit: numberValue(f, 'search_limit'),
            candidate_limit: numberValue(f, 'candidate_limit'),
            time_limit: numberValue(f, 'time_limit'),
            fit_threshold: numberValue(f, 'fit_threshold'),
            hunter_proactive: f.has('hunter_proactive'),
          },
        },
      })}
    >
      <p>
        Set criteria for new research sessions. Use one term per line. Each prepared message needs your
        approval.
      </p>
      <div className="form-grid">
        <List title="Schools" name="schools" values={p.schools} />
        <List title="Affiliations" name="affiliations" values={p.affiliations} />
        <List title="Technical fields" name="technical_fields" values={p.technical_fields} />
        <List title="Job families" name="job_families" values={p.job_families} />
        <List title="Priority companies" name="company_priorities" values={p.company_priorities} />
        <List title="Hiring managers" name="hiring_managers" values={p.hiring_managers} />
        <List
          title="Professional interests"
          name="professional_interests"
          values={p.professional_interests}
        />
      </div>
      <h3>Session limits</h3>
      <div className="form-grid">
        <NumberInput name="target" title="Proactive target" min={1} max={100} value={p.target} />
        <NumberInput name="job_target" title="Target per opening" min={1} max={100} value={p.job_target} />
        <NumberInput name="search_limit" title="Searches" min={1} max={60} value={p.search_limit} />
        <NumberInput name="candidate_limit" title="Prospects" min={1} max={1000} value={p.candidate_limit} />
        <NumberInput
          name="time_limit"
          title="Time limit (seconds)"
          min={30}
          max={604800}
          value={p.time_limit}
        />
        <NumberInput
          name="fit_threshold"
          title="Minimum fit score"
          min={1}
          max={100}
          value={p.fit_threshold}
        />
      </div>
      <label className="check">
        <input type="checkbox" name="hunter_proactive" defaultChecked={p.hunter_proactive} />
        Allow free Hunter research outside job-specific sessions
      </label>
      <p>The cost limit is zero. Paid lookups and use of credits are disabled.</p>
    </Form>
  )
}

function Documents({ data }: { data: z.infer<typeof settings> }) {
  const action = useAction()
  const tracks = data.resume_tracks
  const available = data.documents.filter((doc) => doc.kind === 'resume' && doc.approved)
  function assigned(id: string) {
    if (!tracks) return data.resume === id ? 'In use' : null
    if (id === tracks.ai && id === tracks.general) return 'Both roles'
    return id === tracks.ai ? 'AI implementation' : id === tracks.general ? 'General' : ''
  }
  return (
    <div className="stack">
      <p>
        Upload a PDF up to 10 MB. Review it before approval.{' '}
        {tracks
          ? 'Codex chooses the résumé for each opening.'
          : 'Choosing a résumé turns off application permission until you review it again.'}
      </p>
      {tracks && (
        <details>
          <summary>Change résumé choices</summary>
          <p>Saving changes disables applications and rechecks pending recommendations.</p>
          <form
            className="stack"
            key={JSON.stringify(tracks)}
            onSubmit={(e) => {
              e.preventDefault()
              const form = new FormData(e.currentTarget)
              void action.submit(
                'set_resume_tracks',
                { ai_resume: form.get('ai'), general_resume: form.get('general') },
                'Résumé choices saved',
              )
            }}
          >
            {(['ai', 'general'] as const).map((key) => (
              <label key={key}>
                {key === 'ai' ? 'AI implementation' : 'Software and data'}
                <select required name={key} defaultValue={tracks[key]}>
                  <option value="">Choose approved PDF</option>
                  {available.map((doc) => (
                    <option key={doc.id} value={doc.id}>
                      {doc.name}
                    </option>
                  ))}
                </select>
              </label>
            ))}
            <button disabled={action.busy}>Save résumé choices</button>
          </form>
        </details>
      )}
      <form
        className="inset stack"
        onSubmit={async (e) => {
          e.preventDefault()
          const form = e.currentTarget
          const data = new FormData(form)
          if (
            await action.run(async () => {
              const file = data.get('file')
              if (!(file instanceof File) || file.size > 10 * 1024 * 1024)
                throw new Error('Choose a PDF up to 10 MB.')
              const content = await new Promise<string>((resolve, reject) => {
                const fileReader = new FileReader()
                fileReader.onload = () => resolve(String(fileReader.result).split(',')[1])
                fileReader.onerror = () => reject(new Error('Could not read this document.'))
                fileReader.readAsDataURL(file)
              })
              await call('add_document', { name: file.name, content, kind: data.get('kind') })
            }, 'Document saved for review')
          )
            form.reset()
        }}
      >
        <label>
          PDF document
          <input type="file" name="file" required accept=".pdf,application/pdf" />
        </label>
        <div className="between wrap">
          <select name="kind" aria-label="Document type">
            <option value="resume">Résumé</option>
            <option value="attachment">Attachment</option>
            <option value="evidence">Evidence</option>
          </select>
          <button className="primary" disabled={action.busy}>
            Upload PDF
          </button>
        </div>
      </form>
      <Alert error={action.error} />
      {!data.documents.length && <Empty icon={FileText} title="No saved documents" />}
      {data.documents.map((doc) => (
        <div key={doc.id} className="between wrap row">
          <div>
            <FileLink id={doc.id} name={doc.name} />
            <small>
              {doc.kind === 'resume' ? 'Résumé' : pretty(doc.kind)} ·{' '}
              {doc.approved ? 'Approved' : 'Pending review'}
            </small>
          </div>
          <div className="inline wrap">
            {assigned(doc.id) && doc.approved ? (
              <Badge value="applied">{assigned(doc.id)}</Badge>
            ) : (
              (!doc.approved || (!tracks && doc.kind === 'resume')) && (
                <button
                  disabled={action.busy}
                  onClick={() =>
                    action.submit(
                      'approve_document',
                      { document_id: doc.id, approved: true },
                      'Document approved',
                    )
                  }
                >
                  <Check size={14} />
                  {doc.kind === 'resume' && !tracks ? 'Use résumé' : 'Approve'}
                </button>
              )
            )}
            {!!doc.approved && (
              <button
                disabled={action.busy}
                onClick={() =>
                  action.submit(
                    'approve_document',
                    { document_id: doc.id, approved: false },
                    'Approval withdrawn',
                  )
                }
              >
                Withdraw
              </button>
            )}
          </div>
        </div>
      ))}
    </div>
  )
}

export function PersonalSettings({ section }: { section: string }) {
  const { data, error } = useQuery('candidate_settings', settings, {}, false)
  if (!data) return <Loading error={error} />
  return section === 'profile' ? (
    <ProfileForm item={data.profile} />
  ) : section === 'preferences' ? (
    <Preferences item={data.preferences} />
  ) : (
    <Documents data={data} />
  )
}

export function Answers() {
  const [search, setSearch] = useState('')
  const [editing, setEditing] = useState('')
  const [history, setHistory] = useState(false)
  const { data, error } = useQuery(
    'saved_answers',
    knowledge,
    { search: useDeferredValue(search), history },
    false,
  )
  const action = useAction()
  return (
    <div className="stack">
      <details>
        <summary>Add a verified fact</summary>
        <form
          className="stack"
          onSubmit={async (e) => {
            e.preventDefault()
            const form = e.currentTarget
            if (await action.submit('add_fact', Object.fromEntries(new FormData(form)), 'Fact saved'))
              form.reset()
          }}
        >
          <label>
            Question
            <input name="prompt" required maxLength={5000} />
          </label>
          <label>
            Verified answer
            <textarea name="answer" required maxLength={5000} />
          </label>
          <p>Use Needs answer for personal commitments and declarations specific to one application.</p>
          <button className="primary" disabled={action.busy}>
            Save fact
          </button>
        </form>
      </details>
      <Find label="Search saved answers" value={search} onChange={setSearch} />
      <label className="check">
        <input type="checkbox" checked={history} onChange={(e) => setHistory(e.target.checked)} />
        Include previous revisions
      </label>
      <Alert error={error || action.error} />
      {data && !data.length && <Empty title="No matching answers" />}
      {data?.map((a) => (
        <div className="stack tight row" key={a.id}>
          <div className="between">
            <h3>{a.prompt}</h3>
            {!!a.active && (
              <button className="text" onClick={() => setEditing(editing === a.id ? '' : a.id)}>
                <PencilLine size={14} />
                {editing === a.id ? 'Cancel' : 'Correct'}
              </button>
            )}
          </div>
          <small>
            {pretty(a.scope.split(':')[0])} · {pretty(a.origin)} · v{a.revision} · {dateLabel(a.created)}
            {!a.active ? ' · Superseded' : ''}
          </small>
          {editing === a.id && !!a.active ? (
            <form
              className="stack tight"
              onSubmit={async (e) => {
                e.preventDefault()
                const value = field(new FormData(e.currentTarget), 'value')
                if (await action.submit('correct_answer', { answer_id: a.id, value }, 'Correction saved'))
                  setEditing('')
              }}
            >
              <label>
                Correct answer
                <textarea name="value" defaultValue={a.answer} required maxLength={5000} />
              </label>
              <button className="primary" disabled={action.busy}>
                Save correction
              </button>
            </form>
          ) : (
            <p className="prose">{a.answer}</p>
          )}
        </div>
      ))}
    </div>
  )
}
