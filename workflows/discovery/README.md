# Daily search

Find suitable openings under the saved rules. Start from the dashboard, the local schedule or a connected Windows task. Use the same private store and time zone for all three.

1. Read `system_status`. Stop if the worker is offline, paused or restoring. The owner needs to choose target roles, preferences and allowed registrations. The daily target defaults to 40.
2. Call `start_daily_search` once. Repeated starts that day return the existing run ID. Guided searches read all enabled boards with the configured number of parallel workers. A failed read gets one retry. Classic searches retain their source and grading limits.
3. Use the [supplemental search](platforms.md) playbook for queued platform searches. The local join can finish while those tasks wait. Call `get_search_results` with the run ID. Report sources, distinct openings screened, Codex assessments, qualified openings and shortfall separately. Check exclusions, duplicates, earlier applications and failed reads before explaining an empty shortlist.
4. Keep unknown qualifications in review. Check the employer's requirements against the owner's updated facts before reassessing. In guided mode, review the shortlist after ranking. Imported openings and supplemental listings also wait for a signed-in assessment. Follow the saved employer minimum when it exceeds the general fit floor. A paused decision preserves the source reads. Route eligible openings to [applications](../applications/README.md). An approved employer and active policy are required for actual browser work.

Guided searches first rank distinct postings locally by role, duties, work location, level and employer preference. Each employer contributes its best remaining match in turn. One spot per four goes to adjacent roles while the sample lasts. The sample size is the square root of that pool rounded up, with a minimum of four where available. Codex assesses batches of up to four, reusing unchanged assessments and stopping at the shortlist target or the end of the selected pool. A quota pause keeps completed batches on the shortlist. A later retry reuses saved reads and decisions. A local screening score cannot qualify an opening.

For SAIC, open **Settings → Schedules**, select **SAIC employer review** and save. The separate scan defaults to 09:00 Eastern and a minimum score of 75. Saving after the scheduled time can start today's scan immediately. **Applications → SAIC** shows the saved schedule and last complete results. When enabled, **Check today** starts or reuses today's scan. Use `start_saic_review` only when enabled. Discard an incomplete listing and retry count drift once. Compare the new run's status to `get_saic_review`, which always reads the last successful screening. Leave every SAIC application to the owner.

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

The public catalog supplies 167 registrations, plus a built-in Who Is Hiring reader for verified ATS links. Use **Settings → Discovery sources** for explicit private registrations. The owner can import a single URL from **Applications**. A connected task can use `import_job` for a verified public listing outside a supplemental search. Pass the company, title, specific HTTPS URL, description and any verified optional fields inside `job`. Recheck the returned job ID and decision. An import keeps the opening for review. Discovering a company never registers another board.

## Resolve a qualification

Open **Overview → Roles to assess**. Read the original posting and its open questions. Use **Settings → Personal profile** for reusable experience, skills and eligibility facts. Return to the role and choose **Reassess fit** to refresh qualification against the saved profile and preferences. For missing employer information, see [posting recovery](../applications/recovery.md#correct-a-posting). Use **Research contacts** to queue a networking search for this opening.

When **Confirm a requirement** appears, the owner can supply a factual note about that specific condition, such as language proficiency or weekend availability. The note applies only to this opening under the reviewed profile, preferences and résumé. It stays private and never answers a form. Unresolved conditions still block work. Review the new assessment before using **Trust and queue**. A new confirmation or withdrawal removes a queued job from circulation until the owner reviews it again.
