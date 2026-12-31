# Retained history and workflow decisions

Compared with [the pinned source](https://github.com/MattStew87/career-desk/tree/0cd6856bf8d42744b4c7edea657a04c2aea8fab0). Its public snapshot omits the referenced AGENTS.md and private deployment files.

| Decision | Earlier components | Job Bot boundary |
| --- | --- | --- |
| Reuse | discovery_sources.json, discovery.py, early_discovery.py, saic.py | Use the current public catalog in `jobbot/catalog.json`. Preserve registration state. Validate counts and retry a changed SAIC listing once. |
| Adapt | job_import, job_links, posting_page, intake, wellfound, alert_import, reposts, posting_health | Normalize posting IDs and scoped apply links. Retain source evidence. A blocked platform and a closed role have separate outcomes. |
| Adapt | matching, roles, experience_policy, location_policy, compensation, company_policy, profile, batch_grading | Apply private rules before grading. Keep unknown requirements visible. Protect employer limits again at dispatch. |
| Redesign | answers, answer_search, knowledge, clarification, documents, resume_policy | Store revisions, evidence and question scope. A suggestion never becomes an approved fact on its own. |
| Redesign | store, sessions, worker, api, providers, models, usage | Use Windows paths, user-bound credentials and transactional work leases. Keep accounting separate from permission. |
| Replace with a playbook | browser, browser_view, quick_apply, workflow, recovery, portals, research_access, job_dom | Give complex forms and changed layouts to one browser owner. Keep local checks for verification, evidence, attempts and receipts. |
| Adapt | mail, workspace_gmail, alert_import | Use fresh read-only consent and durable message IDs. Preserve per-message links even in mixed threads. |
| Redesign | networking, proactive, contact_email, contact_work, outreach, networking_score | Rank evidence-backed routes, account for discarded candidates, retain job holds, and require a distinct approval per message. No credit-consuming search by default. |
| Adapt | saic_review, src, tests, tools/replay | Preserve manual employer review, interview stages and isolated test cases. Replace Linux isolation with temporary stores and restricted browser fixtures. |
| Remove | Linux locks, displays and services, automatic board expansion, unrestricted readers, legacy notification and account tooling | No SSH, production store, session transfer, company expansion or live credentials. Use reviewed public parsers. |

## Retained history

The one-time transfer is complete. There is no import command, dashboard or connection to the former service. Keep local application history, existing scores, contacts, previous decisions, message IDs, accepted evidence and suppression records. These prevent duplicates and preserve the evidence behind decisions. A historical status alone cannot authorize a submission or prove a new one.

Reconfiguring [guided enrollment](guided.md) preserves current rules. Use the standard private backup and restore procedure when changing computers.
