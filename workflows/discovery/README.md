# Daily search

Find suitable openings under the saved rules. Start from the dashboard, the local schedule or a connected Windows task. Use the same private store and time zone for all three.

1. Read `system_status`. Stop if the worker is offline, paused or restoring. The owner needs to choose target roles, preferences and allowed registrations. The daily target defaults to 40.
2. Call `start_daily_search` once. Repeated starts that day return the existing run ID. Guided searches read all enabled boards with the configured number of parallel workers. Transient failures can retry. An HTTP 429 makes the source wait across restarts and new searches. A long wait ends this run’s attempt. See **Settings → Background tasks** for the original source failures and the results of any later rechecks. Classic searches retain their source and grading limits.
3. Use the [supplemental search](platforms.md) playbook for queued platform searches. The local join can finish while those tasks wait. Call `get_search_results` with the run ID. Report sources, distinct openings screened, Codex assessments, qualified openings and shortfall separately. Check exclusions, duplicates, earlier applications and failed reads before explaining an empty shortlist.
4. Guided review checks the posting and refreshes missing or outdated Codex assessments in the background. Imported openings and supplemental listings also wait for a signed-in assessment. A paused decision preserves the source reads. Route eligible openings to [applications](../applications/README.md).

In **Applications → Needs review**, an owner can skip an opening or choose **Continue** for a fit warning. If Codex flags a preference conflict, the confirmation asks the owner to accept that exception too. Confirming queues that specific opening under the live application policy, even below the general score minimum. Exclusions, employer minimums, destination checks, holds and submission safeguards still apply. Changing the posting, evidence or assessment invalidates the decision. Continuing saves no personal facts. Employer questions requiring an actual answer still appear under **Needs answer**.

Guided searches first rank distinct postings locally by role, duties, work location, level and employer preference. Each employer contributes its best remaining match in turn. One spot per four goes to adjacent roles while the sample lasts. The sample size is the square root of that pool rounded up, with a minimum of four where available. Codex assesses batches of up to four, reusing unchanged assessments and stopping at the shortlist target or the end of the selected pool. A quota pause keeps completed batches on the shortlist. A later retry reuses saved reads and verified decisions. A paused assessment means the ranking is unfinished. **Retry assessment** can restart automatic applications when they are enabled. A local screening score cannot qualify an opening.

For SAIC, open **Settings → Schedules**, select **SAIC employer review** and save. The separate scan defaults to 09:00 Eastern and a minimum score of 75. Saving after the scheduled time can start today's scan immediately. **Applications → SAIC** shows the saved schedule, latest check status and last complete results. The owner can use **Check now** to request a fresh scan even with the schedule off or today's scheduled scan complete. A request reuses the latest active scan to avoid duplicate work. The daily schedule retains its separate once-per-day trigger. Connected tasks can still call `start_saic_review` when enabled. Discard an incomplete listing and retry count drift once. `get_saic_review` reports the latest attempt while keeping the last successful screening available. Leave every SAIC application to the owner.

```mermaid
flowchart LR
  Start --> Boards
  Start --> Feeds
  Boards --> Join
  Feeds --> Join
  Start --> Platforms --> Review
  Join --> Rank --> Review
  Rank --> Applications
```

The public catalog includes employer boards. The Who Is Hiring reader looks for verified ATS links. Review-only listing pages cover the first page of public search results and cannot authorize a submission. Use **Settings → Discovery sources** for explicit private registrations. A connected task can use `import_job` for a verified public listing outside a supplemental search. Pass the company, title, specific HTTPS URL, description and any verified optional fields inside `job`. Recheck the returned job ID and decision. An import keeps the opening for review. Discovering a company never registers another board.

## Resolve a qualification

Open **Applications → Needs review** or **Overview → Roles to assess**. Read the unmet requirements and choose **Skip job** when the opening is unsuitable.

If the work arrangement is missing, verify it on the original posting first. Select **Confirm arrangement** to check it against your preferences. Use **Confirm a requirement** for a specific missing fact such as experience with a skill. Enter the evidence and choose **Confirm and continue**. For a gap identified by Codex, choose **Provide missing facts** and **Save facts for review**. Codex checks the updated evidence for that opening. A conflict with the saved profile or search limits still blocks the application.

Use **Settings → Personal profile** for reusable experience, skill and eligibility information and **Settings → Job preferences** for work arrangements and locations. Update these only when accurate. Return to the role and request **Review updated facts** when shown. For missing employer information, see [posting recovery](../applications/recovery.md#correct-a-posting). The deterministic qualification checks and existing fit thresholds still apply.

Each note is scoped to this opening under the reviewed profile, preferences and résumé. It never answers an application form directly. A changed note or withdrawal requires a fresh assessment. Eligible trusted openings proceed automatically when authorized. Use **Trust opening** for a verified imported or corrected listing. With automatic applications off, review the shortlist or use **Trust and queue** in classic mode.
