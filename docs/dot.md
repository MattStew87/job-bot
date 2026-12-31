# Run Job Bot in a connected task

1. Install the project on the Windows computer. Start the local worker. Keep the computer online and the desktop app open.
2. In [your Dot profile](https://help.openai.com/en/articles/20001530-getting-started-with-your-dot), check **Computers**. Only the owner can grant access. Codex access does not establish Dot access.
3. Ask Dot to create a local Codex task in this checkout and use the [job-bot skill](../.agents/skills/job-bot/SKILL.md). The repository contains the skill under `.agents/skills`. Start a fresh local task after installing or updating it.
4. Start with a read-only check. Ask for worker health, whether work is paused and today's saved totals. Compare the result with the dashboard. Avoid sharing personal data in the recap.

Run the same check from the project root in PowerShell.

```powershell
.\.venv\Scripts\python.exe -m jobbot tools system_status get_daily_summary
.\.venv\Scripts\python.exe -m jobbot tool system_status
.\.venv\Scripts\python.exe -m jobbot tool get_daily_summary
```

For a [daily briefing](../workflows/reporting/README.md), ask for the saved recap. Include a request to start search or networking only when you want that work. Use `.\jobbot.ps1 Tools` for the full list.

**Settings → Background tasks → Open workflows** shows unfinished work. Expand a run to see the remaining steps, their owners and any failures. A successful source recheck confirms the source works for future searches. It leaves the original search results unchanged. “Waiting for Dot” means a connected task needs to pick up the work.

**Settings → Schedules** lets the Windows worker start daily searches, SAIC scans and networking research. If the worker was offline, it can start today's work when it comes back. A daily search can lead to applications when automatic submission is enabled. SAIC lists matches for review. The networking schedule queues research for Dot. It cannot approve or send messages.

The CLI accepts tool input as a JSON object over standard input. Pass `--stdin` after the tool name. Use the returned tool schemas to validate field names. The dashboard and CLI share the same transactions. Browser work needs an application claim and an explicit handoff.

If a connected task reports `OperationalError` while the dashboard is online, request normal sandbox approval for the specific Job Bot tool and retry the read. Windows keeps the shared database outside the project. Keep that location private. If approval is unavailable, leave work queued.

For a first check, use a request such as “Use Job Bot on the connected Windows computer. Report only worker status, the pause flag and today's saved totals. Do not start searches, claim jobs, read messages or send anything.” A recap needs only `system_status` and `get_daily_summary`. The separate `get_work` command checks availability and can mark expired claims for recovery.

If the skill is absent, confirm the local task opened this repository, the [skill file](../.agents/skills/job-bot/SKILL.md) is present, and the desktop app can access the project. Start a fresh local task. If the task cannot reach the private Windows installation, leave browser work queued. A development checkout in Codex Cloud uses its own synthetic store.

## Verified boundary

Codex on Windows discovered the repository skill through [skills/list](https://learn.chatgpt.com/docs/app-server). Isolated CLI tests coordinated a daily search, claimed supplemental research, saved a contact, replayed the result and verified one unsent draft across separate processes. The worker and mail checkpoint do not depend on Dot availability.

A specific Dot connection, employer logins and access after power loss require checks on the installed computer. A local CLI test cannot establish a cloud browser connection. Leave a task queued when the computer or browser is unavailable. Never forward the local server to the internet.

## Request a guided day

“Run my guided Job Bot day on Windows. Start or resume today's job search and networking. Research promising employers in parallel, check LinkedIn when email is unavailable, save drafts and show me one shortlist. Wait for my application approvals and keep outreach off.”

Use Dot’s own browser first for public research. If the local Playwright worker hands off a form, prefer Dot’s browser when it has the required access. Keep private files and existing sessions on their original computer. Use a connected browser only when the task requires it. Never transfer cookies, sign-in codes or active forms. This preference guides the task. The worker enforces a single claim and destination checks but cannot select a remote browser.

Check `system_status` before starting. With automatic applications on, the worker can queue eligible jobs as soon as they are ranked. For a review-only day, disable automatic applications before starting a search. With automatic applications off, approval covers the selected version of the job and résumé. If a form needs help, Dot uses the [interactive browser workflow](../workflows/applications/interactive.md) after the local browser releases it. Each networking message and invitation needs separate owner approval in either mode.

The [connected skill](../.agents/skills/job-bot/SKILL.md) assigns one research claim per agent. A repeat uses saved results. If one employer takes longer, finish the others. The [guided workflow](guided.md) explains approval and handoff boundaries.
