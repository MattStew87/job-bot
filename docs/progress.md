# Implementation checklist

The [assignment](../IMPLEMENTATION_PLAN.md) defines the acceptance criteria. Check a phase after its isolated verification passes. Record external account checks separately.

- [x] 0. Inspect both repositories, Windows and supported integrations. Record the [design](architecture.md) and [migration inventory](migration.md).
- [x] 1. Private storage, installation, backups, publication checks and local dashboard.
- [x] 2. Resumable work, concurrent claims and the [local Dot interface](dot.md).
- [x] 3. Evidence, scoped answers, [application routing](../workflows/applications/interactive.md) and receipts. Verified in isolated Chrome and on loopback.
- [x] 4. [Daily collection](../workflows/discovery/README.md), qualification, [advisory usage](models.md) and manual employer review. Read-only checks and synthetic replays are recorded in [evaluation](evaluation.md).
- [x] 5. [Gmail](../workflows/inbox/README.md) sync, reconciliation, interviews and outcomes. Mocked OAuth and mail only.
- [x] 6. [Networking](../workflows/networking/README.md), research, holds, exact approvals and [delivery](../workflows/networking/delivery.md). Verified with isolated browser menus, fake Gmail and synthetic receipts.
- [x] 7. Dashboard interactions, [operational metrics](metrics.md), Chrome checks at 1440 and 390 pixels and automated accessibility checks on the four main views.
- [x] 8. One-time offline transfer (retired), frozen [evaluations](evaluation.md), [Windows](windows.md) install and restart, private [Cloud and CI](cloud.md) verification.
- [x] 9. [Isolated daily run](evaluation.md#isolated-daily-run), [20 critical scenarios](features.md#critical-scenarios), privacy checks, synchronized commits and [activation guide](activation.md).

Production schedules, real applications, paid model calls and outbound communications stay off during development. The [readiness guide](features.md#what-runs-where) separates the completed implementation from real account, sign-in and owner approval checks.

## Guided revision

- [x] 1. Restrict the local Codex SDK to signed-in text decisions. Check both quota windows, malformed output and tool refusal. Run the synthetic sign-in check separately on the installed PC.
- [x] 2. Reconcile archived answers, local exceptions, company preferences, referral rules and approved résumé tracks. Test an offline restore.
- [x] 3. Rank plausible openings against evidence. Preserve exclusions, deduplication, the fit floor and per-job PDF selection.
- [x] 4. Expose a single owner shortlist and independent, repeatable research handoffs for Dot.
- [x] 5. Bind claim, reservation and dispatch to the reviewed job and evidence. Recheck interrupted work and file bytes.
- [x] 6. Rehearse the day in a temporary store with synthetic mail, two uploads, a late receipt and unsent drafts.

The release checks include independent quota pauses, recovery after a rejected model response, employer minimums, exact PDF uploads after restart, contact history and a phone-width approval and revocation test.

The signed-in Windows rehearsal used four synthetic openings and one supported written answer. Both résumé choices matched the work, an excluded role stayed out and an unsupported mandatory skill required clarification. The SDK uses native subscription routing. A configured API endpoint stops the decision before the thread starts.

See [the guided workflow](guided.md) for operating instructions. Account availability and real portal access are private installation checks.

## Guided day follow-up

- [x] Screen all enabled boards locally, balance employers and send a focused selection to signed-in Codex.
- [x] Verify inbox ordering, additive Gmail labels, alert recognition and a simpler unmatched-mail review.
- [x] Prefer Playwright where supported and hand off interactive forms safely.
- [x] Require a LinkedIn check before closing an otherwise suitable contact without a route.
- [x] Rehearse the combined workflow with temporary data and verify the installed service with submissions and outreach off.

## Correspondence and review

- [x] Reproduce the classification, authentication and title matching failures using private checks and synthetic fixtures.
- [x] Distinguish rejections from confirmations and reconcile only verified decisions against submitted applications.
- [x] Expose fit checks in Applications, clarify inbox labels and keep permissions in Settings.
- [x] Verify replay safety, inbox coverage, browser guidance and deployment.
- [x] Check explicit role names in rejection footers and explain unresolved matches on the inbox row.
- [x] Remove routine posting edits and manual submission entry. Keep possible submissions visible and protected from duplicates.
- [x] Show the SAIC schedule, allow manual checks at any time and keep previous results visible during a scan.
- [x] Restore signed-in review of ambiguous hiring mail and retry deferred decisions after quota resets. Verify matching, private exclusions, duplicate protection and Gmail label authentication with synthetic messages.
- [x] Connect missing facts, opening-specific evidence, fresh rankings and skip actions in the dashboard.
- [x] Queue trusted qualified applications automatically when authorized. Recheck the daily target, referral holds, prior attempts, résumé, destination and permission. Keep outreach approvals separate.
- [x] Retire the one-time transfer path. Keep application history, correspondence, interview origins and duplicate protection together.
- [x] Distinguish complete boards from listing pages, report source failures and rechecks, and preserve valid assessments across retries.
- [x] Show manual scan progress independently of the SAIC schedule. Support selecting filtered drafts across pages for review with exact-text approvals.
- [x] Verify the simplified application, inbox, networking and settings views from phone to desktop.
