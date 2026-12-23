# Job Bot

Job Bot runs on your Windows computer. It stores your search, application and networking history in a private SQLite database. A connected Dot task can use local tools while the worker runs independently.

## Start on Windows

Use Python 3.12, Node 22.12 or later, PowerShell and Chrome. Open PowerShell in the checkout.

```powershell
.\jobbot.ps1 Install
.\jobbot.ps1 Start
.\jobbot.ps1 Open
```

**Open** launches a single-use local sign-in link. The dashboard binds to `127.0.0.1:8787`. Keep it on loopback. Production applications, sending and schedules start disabled.

Follow [the activation checklist](docs/activation.md) for a first day with live permissions off. To preserve Career Desk records, [preview a private import](docs/legacy-export.md) before starting live work. See [Windows operations](docs/windows.md) for restart, backup and recovery.

Use `-Python` with the path to Python 3.12 on first install if the launcher is unavailable. Use `-DataDir` with the same private directory on each command to override `%LOCALAPPDATA%\JobBot`.

| Command after `.\jobbot.ps1` | Purpose |
| --- | --- |
| `Health`, `Stop` | Check integrity and worker heartbeat or shut down gracefully. |
| `Dev` | Rebuild the dashboard on edits. Run the server in a second terminal. |
| `Verify` | Check formatting, build, run isolated tests and scan the Git index. |
| `Backup` | Save a consistent SQLite snapshot including documents. Keep the snapshot private. |
| `Restore -Snapshot <file> -Destination <new-directory>` | Keep the original store. Open the restored copy paused with permissions cleared. |
| `Tools` | List validated JSON tools available to a connected task. |

[Read the implementation plan](IMPLEMENTATION_PLAN.md) for the Windows setup, workflow design, milestones, and acceptance criteria.

## Follow a workflow

| Playbook | What starts it | When you step in |
| --- | --- | --- |
| [Daily briefing](workflows/reporting/) | A recap or daily run request | Review exceptions and outcomes |
| [Discovery](workflows/discovery/) | A scheduled search or a one-time request | Check missing qualifications and manual roles |
| [Applications](workflows/applications/) | A scheduled search or a request to Dot | Answer missing questions together |
| [Networking](workflows/networking/) | A schedule, a referral hold or a research request | Review each recipient and message before sending |
| [Inbox](workflows/inbox/) | New mail or a scheduled catch-up | Review ambiguous matches when needed |

Track implementation and external checks in the [progress record](docs/progress.md).

## Check the implementation

The [architecture](docs/architecture.md) explains how work resumes and how the worker avoids repeating uncertain actions. The [readiness guide](docs/features.md) maps all 20 critical scenarios to tests and lists the remaining account checks. See [evaluation results](docs/evaluation.md), [operational metrics](docs/metrics.md) and [Codex Cloud and CI](docs/cloud.md) for reproducible verification.

## How the playbooks work

Each playbook defines a trigger, the steps, a recovery path, and the evidence required to finish. The diagrams show which path to take. Save progress after each step so a restart can continue safely.

- Use scripts for fixed rules, deduplication, and receipts.
- Use [advisory models](docs/models.md) for narrow questions. The optional OpenAI Responses API requires separate permission and billing. Check the cited evidence before accepting a draft.
- Give a [connected Dot task](docs/dot.md) work that needs browser interaction or investigation. A local worker keeps monitoring mail between Dot tasks.
- Keep approvals in the local database. A playbook alone cannot authorize an application or message.

## Public repository

Use synthetic examples. Keep profiles, résumés, answers, contact lists, mail, browser sessions, credentials, logs, and databases outside the checkout. Review the staged diff and run `.\.venv\Scripts\python -m tools.privacy` before committing. Repeat with `--revision HEAD` before pushing. Review the content even when the scan passes.

## Development reference

The [Career Desk source snapshot](https://github.com/MattStew87/career-desk/tree/0cd6856bf8d42744b4c7edea657a04c2aea8fab0) provided the public discovery catalog and reference workflows. The [migration inventory](docs/migration.md) records what was reused, redesigned and removed.
