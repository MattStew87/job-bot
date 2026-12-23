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

## Preview and import

The default target is the private store for the current Windows account. For a different destination, use `--home $target` immediately before `migrate` and pass the same location to the PowerShell launcher with `-DataDir $target`. Use a dedicated local directory outside every checkout.

1. Close the application browser work and resolve outstanding claims. Disable daily, networking, employer and inbox schedules in Settings. Remove any live grants with the [activation commands](activation.md). Stop the worker with `.\jobbot.ps1 Stop`. A stale worker heartbeat can take 30 seconds to expire.
2. Run the preview. It validates file size, schema, links, duplicate IDs, locations, document hashes and the proposed changes against an in-memory copy. Check the warnings in the private export and the count of records that need review.

```powershell
.\.venv\Scripts\python.exe -m jobbot migrate $export
```

3. After reviewing the preview, run the import with the same file and target.

```powershell
.\.venv\Scripts\python.exe -m jobbot migrate $export --apply
.\jobbot.ps1 Health
.\jobbot.ps1 Start
.\jobbot.ps1 Open
```

The report groups new records, exact duplicates, matches to local entities and items for review. The importer uses a single write transaction, makes a verified backup before changes and checks the result before commit. A failure rolls back the transaction. An identical re-import reports `unchanged`. If a previously imported ID has different contents, reconcile the original or try a separate fresh target. The utility never overwrites that record.

4. Open **Settings → Imported history**. Compare counts, notices and the backup name with the command output. Inspect any missing documents or unsupported registrations. Job links open application details. Existing verified history takes precedence. An application time, a confirmed state and positive historical evidence are required to mark a submission as confirmed. Uncertain submissions remain stopped for review. Imported correspondence is metadata only. It cannot establish a new live receipt. Historical contact activity suppresses duplicate cold outreach.
5. Review each reusable answer, piece of supporting evidence and mapped preference individually. Confirming any of them revokes application permission. Documents require separate approval. New source registrations start disabled and untrusted. Existing registrations keep their current settings. Bookmarks, unsupported preferences and unscoped private decisions are reference material. Re-enter those decisions in the appropriate local settings. Connect Gmail and other providers separately if needed.

## Roll back an import

Stop the worker and identify the named pre-import snapshot under the target directory's `backups` folder. Set `$backup` to its full path and `$recovered` to a **new** private directory.

```powershell
.\jobbot.ps1 Restore -Snapshot $backup -Destination $recovered
.\jobbot.ps1 Health -DataDir $recovered
.\jobbot.ps1 Start -DataDir $recovered
.\jobbot.ps1 Open -DataDir $recovered
```

Review changes made after the snapshot, especially any possible submissions and deliveries. The recovery copy starts paused with grants, credentials and schedules unavailable. Follow the [restore review](activation.md) before resuming. Keep the original private store intact until you have verified the recovery and selected which store to keep using. A database rollback cannot undo an external action.
