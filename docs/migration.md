# Career Desk migration inventory

Compared with [the pinned source](https://github.com/MattStew87/career-desk/tree/0cd6856bf8d42744b4c7edea657a04c2aea8fab0). Its public snapshot omits the referenced AGENTS.md and private deployment files.

| Decision | Reference in Career Desk | Job Bot boundary |
| --- | --- | --- |
| Reuse | discovery_sources.json, discovery.py, early_discovery.py, saic.py | The public catalog contains 105 Ashby, 59 Greenhouse, two Lever and one Remotive entry. Preserve registration state. Validate counts and retry a changed SAIC listing once. |
| Adapt | job_import, job_links, posting_page, intake, wellfound, alert_import, reposts, posting_health | Normalize posting IDs and scoped apply links. Retain source evidence. A blocked platform and a closed role have separate outcomes. |
| Adapt | matching, roles, experience_policy, location_policy, compensation, company_policy, profile, batch_grading | Apply private rules before grading. Keep unknown requirements visible. Protect employer limits again at dispatch. |
| Redesign | answers, answer_search, knowledge, clarification, documents, resume_policy | Store revisions, evidence and question scope. A suggestion never becomes an approved fact on its own. |
| Redesign | store, sessions, worker, api, providers, models, usage | Use Windows paths, user-bound credentials and transactional work leases. Keep accounting separate from permission. |
| Replace with a playbook | browser, browser_view, quick_apply, workflow, recovery, portals, research_access, job_dom | Give complex forms and changed layouts to one browser owner. Keep local checks for verification, evidence, attempts and receipts. |
| Adapt | mail, workspace_gmail, alert_import | Use fresh read-only consent and durable message IDs. Preserve per-message links even in mixed threads. |
| Redesign | networking, proactive, contact_email, contact_work, outreach, networking_score | Rank evidence-backed routes, account for discarded candidates, retain job holds, and require a distinct approval per message. No credit-consuming search by default. |
| Adapt | saic_review, src, tests, tools/replay | Preserve manual employer review, interview stages and isolated test cases. Replace Linux isolation with temporary stores and restricted browser fixtures. |
| Remove | Linux locks, displays and services, automatic board expansion, unrestricted readers, legacy notification and account tooling | No SSH, production store, session transfer, company expansion or live credentials. Use reviewed public parsers and explicit private imports. |

Private registrations and live histories require a separate export. Public source counts say nothing about current provider availability.

## Guided enrollment

Compare original records by stable ID and answer digest before adding missing history. Keep employer-specific and unsupported records inactive until reviewed. Test against a private copy with outbound permissions off and verify a restore before changing the installed store. Bind approved documents by verified digest and preserve prior skips, uncertain submissions, existing schedules and mailbox permissions. See [guided enrollment](guided.md).
