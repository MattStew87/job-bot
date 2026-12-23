# Export an offline Career Desk backup

Use a complete SQLite backup made by Career Desk's backup operation. Keep the backup, any copied documents and the export in directories accessible only to your Windows account and outside every Git checkout. Select the files explicitly. The exporter refuses SQLite WAL, SHM and rollback-journal sidecars because an active database or incomplete copy can omit committed changes.

```powershell
.\.venv\Scripts\python.exe -m jobbot.legacy $snapshot $export
.\.venv\Scripts\python.exe -m jobbot.legacy $snapshot $export --documents $copiedDocuments
```

`$snapshot` is the offline `.sqlite3` file, `$export` is a new JSON file in an existing private directory, and `$copiedDocuments` is an optional copy of the legacy `documents` folder itself. Use one command. The exporter reads SQLite in immutable, read-only mode and prints category counts and warnings. It writes the JSON through a temporary file in the same directory and publishes it without replacing an existing file. The destination filesystem must support hard links. On Windows the temporary file inherits the directory's access controls.

Review the counts and warnings before using Job Bot's dry-run import. A live transfer still requires the owner to obtain the offline backup and choose the optional documents through the legacy installation's authorized process. The exporter never discovers a production database, reads a browser profile, loads legacy Python code, or connects to a service.

## Version 1 records

The private JSON object uses `format: "jobbot.career-desk"`, `version: 1`, `warnings`, and `records`. Each category in `records` is an array. Every item has a string `id` that is stable across exports of the same data. Legacy IDs carry forward where possible. Derived records prefix the legacy key with the record type. Timestamps are UTC epoch seconds. Links use `job_id`, `document_id`, `contact_id`, or `message_id` where applicable.

| Category | Legacy fields and handling |
| --- | --- |
| `jobs` | Posting identity, company, title, public posting and application links, description, location, source, posting date, confirmed annual USD salary fields, and explicit closure. Requisition comes from `requirements.posting.requisition`. |
| `applications` | One history record per job with a reported application or recorded submission state. Preserves rejection and other outcomes, application time, and the submission state, including pending. Pending indicates an attempt requiring review. |
| `evidence` | `submitted`, `email_receipt`, and `reconciled` events. Exports the known receipt or reconciliation fields with the job and message link when available. |
| `interviews` | Current interview or assessment, recognized stage transitions, and linked interview or assessment correspondence. |
| `answers` | Current saved questions and answers. Legacy answers lack structured scope, so `scope` is `{}`. Only explicit user answers with a ready review and no unresolved source references have `approved: true`. Scope and suitability still require review in Job Bot. |
| `knowledge` | Verified evidence text, category, source label, and timestamp. |
| `documents` | Approved, undeleted résumés, their metadata and stored text, and the selected AI or general résumé slot when present. An explicitly supplied PDF is included as `content_base64` only if the expected relative path, size, PDF signature, and legacy SHA-256 all match. DOCX bytes are excluded. |
| `preferences` | Typed job search preferences for role, location, compensation, work schedule and search limits. Profile identity, provider settings and permissions are excluded. |
| `sources` | Supported source registration types, locators, enabled flags, and last check timestamps. The flags record legacy state for review. |
| `contacts` | A contact's identity, public profile, history status, found email route, and links to exported jobs. |
| `correspondence` | Message IDs, thread IDs, category, timestamps, job links, and contact conversation markers. Verification messages and message bodies are excluded. |
| `employers` | Candidate portal bookmarks and historical check timestamps. |

Web links exclude user information, fragments, and query fields outside a small posting-identity list. The utility ignores browser sessions, secrets, provider tokens, arbitrary settings, screenshots, source errors, drafts, mail bodies, queues and effect reservations. An unsupported table, invalid row, or unavailable opted-in PDF produces a warning. Legacy IDs for excluded documents are dropped from foreign key fields. The export can contain sensitive answers, résumé contents, correspondence IDs and contact data, so keep it private throughout the import and retention process.
