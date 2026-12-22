# Job Bot

Job Bot is a proposed workflow for finding jobs, applying, and tracking replies. Dot coordinates the work. Local scripts handle repeatable steps and keep the record of what happened.

**Status** — Design only. This repository contains playbooks and diagrams. There is no runnable worker or dashboard yet.

[Read the implementation plan](IMPLEMENTATION_PLAN.md) for the Windows setup, workflow design, milestones, and acceptance criteria.

## Follow a workflow

| Playbook | What starts it | When you step in |
| --- | --- | --- |
| [Applications](workflows/applications/) | A scheduled search or a request to Dot | Answer missing questions together |
| [Networking](workflows/networking/) | A request to find suitable people | Review each recipient and message before sending |
| [Inbox](workflows/inbox/) | New mail or a scheduled catch-up | Review ambiguous matches when needed |

The proposed dashboard shows progress, unanswered questions, outreach drafts, and application history including interviews, rejections, and offers. A single job waiting for help leaves the rest of the batch free to continue.

## How the playbooks work

Each playbook defines a trigger, the steps, a recovery path, and the evidence required to finish. The diagrams show which path to take. Save progress after each step so a restart can continue safely.

- Use scripts for fixed rules, deduplication, and receipts.
- Use the OpenAI Agents SDK where a script needs a bounded model decision, such as interpreting a reply. Validate the result before changing a record.
- Give Dot tasks that need browser interaction or investigation. A local worker keeps monitoring mail between Dot tasks.
- Keep approvals in the local database. A playbook alone cannot authorize an application or message.

## Public repository

Use synthetic examples. Keep profiles, résumés, answers, contact lists, mail, browser sessions, credentials, logs, and databases outside the checkout. Review the staged diff and scan for secrets before pushing. The initial ignore rules allow only these documentation paths by default.

## Development reference

[Career Desk source snapshot](https://github.com/MattStew87/career-desk/tree/0cd6856bf8d42744b4c7edea657a04c2aea8fab0) is the starting reference for discovery, answer reuse, inbox matching, and submission checks. Port individual functions with tests. Keep private configuration and runtime data separate.
