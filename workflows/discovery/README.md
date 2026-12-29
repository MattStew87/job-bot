# Daily search

Find suitable openings under the saved rules. Start from the dashboard, the local schedule or a connected Windows task. Use the same private store and time zone for all three.

1. Read `system_status`. Stop if the worker is offline, paused or restoring. The owner needs to choose target roles, preferences and allowed registrations. The daily target defaults to 40.
2. Call `start_daily_search` once. Repeated starts that day return the existing run ID. The local worker reads a rotating group of enabled sources in parallel. A failed read gets one retry. The worker records incomplete sources and ranks complete results within the configured grading limit.
3. Use the [supplemental search](platforms.md) playbook for queued platform searches. The local join can finish while those tasks wait. Call `get_search_results` with the run ID. Report the actual number qualified, duplicates, skipped history, unavailable sources, grading limit and remaining shortfall.
4. Keep unknown qualifications in review. Check the employer's requirements against the owner's updated facts before reassessing. In guided mode, review the shortlist after ranking. Imported openings and supplemental listings also wait for a signed-in assessment. Follow the saved employer minimum when it exceeds the general fit floor. A paused decision preserves the source reads. Route eligible openings to [applications](../applications/README.md). An approved employer and active policy are required for actual browser work.

For SAIC, only use `start_saic_review` if enabled. Its independent schedule defaults to 09:00 Eastern and its review threshold to 75. Discard an incomplete listing and retry count drift once. Compare the new run's status to `get_saic_review`, which always reads the last successful screening. Leave every SAIC application to the owner.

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

Open **Overview → Roles to assess**. Read the original posting and its open questions. Use **Settings → Personal profile** for reusable experience, skills and eligibility facts. Return to the role and choose **Reassess fit**. For missing employer information, [verify and correct the posting](../applications/recovery.md#correct-a-posting).

When **Confirm a requirement** appears, the owner can supply a factual note about that specific condition, such as language proficiency or weekend availability. The note applies only to this opening under the reviewed profile, preferences and résumé. It stays private and never answers a form. Unresolved conditions still block work. Review the new assessment before using **Trust and queue**. A new confirmation or withdrawal removes a queued job from circulation until the owner reviews it again.
