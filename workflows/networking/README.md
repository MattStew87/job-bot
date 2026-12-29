# Networking

Find reachable professionals with a verifiable reason to talk. Start with `system_status`. If the computer is unavailable or paused, leave work queued.

1. For the configured daily session use `start_daily_networking`. A second start on the same local date returns the existing session. Use `start_networking_search` with a stable trigger for an extra requested session. A job hold already starts a separate search.
2. Find a research item in `get_work`, call `claim_task` and use its subject as the search ID for `get_networking_targets`. Read its preferences, role, deadline, candidate limit and next queries. Renew with `heartbeat` before the ten-minute lease expires.
3. For a specific job look for the exact opening's hiring manager first. Record direct evidence of responsibility with the posting URL, requisition or job ID in the opening evidence scope. A repost alone is insufficient. Then check the relevant team, recruiter and shared connections. For proactive sessions rotate professional directories, schools, associations, conference speakers and team pages. Respect access rules. Never pay for a lookup or use credits. Keep Hunter limited to individual openings unless preferences explicitly allow proactive research.
4. Inspect the named person's visible contact section and More menu without starting a message or invitation. Pass the expected and observed names, source URL and visible options to `inspect_contact_options`. For a public professional bio, set `"public": true` and put the bio link in **source_url**. Include **profile_url** only for a LinkedIn person profile. Include role, accessible label, enabled state and any visible description, link or first-degree badge. Prefer a published individual email, then a free message, then an available connection request.
5. Record observed profiles, relationship, routes and short source excerpts. For a public professional bio, use `"kind": "professional"` in the evidence. Copy a short topic exactly from the excerpt. For proactive searches, find an excerpt containing a saved search term. A shared professional interest is enough. Never infer an email, invent a relationship or paste a whole profile. Include failed candidates and empty queries so losses remain measurable.
6. Submit one listed query ID and its candidates with the search ID and token to `save_contact_research`. Repeat for the next available queries until the target or a limit is reached. Use at most 100 candidates per query and stay within the remaining budget. The last result closes the task. An identical replay is safe. For a technical failure use `report_task` with retry or blocked. After losing a lease, reclaim the task and reread the remaining queries.

```mermaid
flowchart TD
  A[Search for people] --> B[Check fit and remove duplicates]
  B --> C{Verified contact route?}
  C -->|No| D[Record reason and continue search within limit]
  C -->|Yes| E[Draft from verified details]
  E --> F{You approve the recipient, channel and text?}
  F -->|Edit| E
  F -->|Decline| G[Close without sending]
  F -->|Approve| H[Check prior sends and claim draft]
  H --> I[Send once]
  I --> J{Delivery recorded?}
  J -->|Yes| K[Track replies]
  J -->|Unclear| L[Check sent history before retry]
```

**Approval** — Use `prepare_outreach` to inspect a candidate's draft. Direct the owner to Networking for review. Follow the [delivery playbook](delivery.md) separately.

**Recovery** — If the search falls short, report how many candidates lacked a contact route or supporting evidence. Never invent details to fill the quota.

**Done** — Report found, ready, target, shortfall and loss counts from the saved session. Declining a draft may reopen the remaining search. Keep applications held until the owner chooses Release hold. No research outcome, timeout or reply releases an application.
