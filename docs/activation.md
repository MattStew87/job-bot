# Start using Job Bot

**A new install starts with applications, sending, paid calls and schedules off.** You can search, review roles and prepare drafts with all four off. Keep the Windows computer online for local work. Keep real data on that computer, outside Git and Codex Cloud.

## 1. Check the installation

Open PowerShell in the project. Follow [Windows installation](windows.md) first if needed. These commands use the default store. For a custom store pass the same `-DataDir` to the launcher and `--home` before each Python subcommand.

```powershell
.\jobbot.ps1 Start
.\jobbot.ps1 Health
.\jobbot.ps1 Open
```

Check for an online worker, integrity `ok`, no restore warning and no unexpected permissions. **Open** signs the current tab in once. Keep the link private. Never forward this service. **Lock dashboard** signs out the tab. **Pause** stops new work. Neither can recall a request already sent.

## 2. Prepare private information

- [ ] If bringing over Career Desk, stop the worker and follow [export, preview and import](legacy-export.md). Start with a complete offline backup. Inspect the dry run and warnings before choosing to apply it. Compare history and review imported records before any live action.
- [ ] In **Settings → Personal profile**, enter the facts you want to use. Keep coding, professional and production experience separate. For each tool, count live systems work within paid time, and paid time within the total. Leave unknowns blank. Enter zero only when you know you have no experience in that category. Check the work-status reuse choice.
- [ ] In **Documents**, select and approve the right PDF résumé. Check **Saved answers** for old or employer-specific claims.
- [ ] In **Job preferences**, set roles, locations, work arrangements, salary, exclusions, referral priorities, holds and limits. Begin with a small daily target. Leave permitted hosts empty for discovery alone.
- [ ] Check **Discovery sources**. Enable the boards you want read. Trust only verified sources. Aggregated or manually imported listings need review.
- [ ] In **Networking**, set interests, research limits and whether free Hunter research may extend beyond an individual opening. Review every proposed recipient and message in **Networking → Drafts**.
- [ ] Save a private backup from **Usage and backups**. It contains private history and documents. Protect the folder with Windows account permissions.

## 3. Try a single day

1. Check **Settings → Permissions**. Keep every permission off for a review-only run.
2. Choose **Overview → Start search**. This reads enabled public sources. Check matches, shortfalls and failed sources. A second start that day reuses the same run. Check **Settings → Workflows** for paused or blocked work.
3. Open **Applications** to verify original postings, scores, links and unknowns. **Trust and queue** can start work immediately if applications are enabled. **Queue blockers** explains what is holding a job. **Needs answer** groups compatible questions. A networking hold needs a separate release.
4. Follow the [connected task check](dot.md) if using Dot. Compare its read-only recap to Overview. Complex forms and contact research wait for a connected browser. Local mail and search work can continue while Dot is away.
5. Compare the [daily briefing](../workflows/reporting/README.md) with the dashboard. Treat uncertain submissions and deliveries as possible external actions. Reconcile them before any retry.

## 4. Choose independent capabilities

Every row is optional. **Only the owner should activate a capability**, from an interactive Windows terminal after reviewing the queue. Enter the displayed one-time phrase for the intended action or press Enter to cancel. For the commands below set `$bot = '.\.venv\Scripts\python.exe'`.

| Capability | Preparation and activation |
| --- | --- |
| Gmail reading | Follow the [Gmail setup](../workflows/inbox/README.md). Set `$client` to the private desktop OAuth JSON path. Use `& $bot -m jobbot connect-gmail read $client` and complete Google consent. Request a check in **Connections**. Inspect last success, issuer rules and unmatched mail. The first check can read up to 30 days. |
| Applications | Review every waiting job, answer, limit and document. Enter exact lowercase **Permitted application hosts**. Playwright tries supported Greenhouse, Ashby and Lever URLs first. Add other known native forms under **Additional Playwright hosts**. **Prefer Dot** takes priority. Use `& $bot -m jobbot authorize applications` only when all eligible queued jobs may proceed. Profile, preferences, résumé and source changes can require fresh permission. |
| Gmail labels | Optional. Read [scope and labeling behavior](../workflows/inbox/README.md#optional-gmail-labels) first. Connect the same mailbox with `& $bot -m jobbot connect-gmail labels $client`, then use `& $bot -m jobbot authorize labels` to enable writes during inbox checks. |
| Gmail sending | Use `& $bot -m jobbot connect-gmail send` to reuse the connected desktop client or append `$client` to supply its JSON again. Google requests separate consent for the same mailbox. After checking the account, use `& $bot -m jobbot authorize email`. Each delivery requires approval of the exact recipient, text and attachments. |
| Automatic applications | Once guided applications are enabled, review the shortlist and run `& $bot -m jobbot authorize automatic` to let the worker queue eligible jobs on approved sites. This can include earlier openings. Unknown facts, holds and untrusted postings still block submission. Use `& $bot -m jobbot disable automatic` to return to shortlist approval. |
| LinkedIn | Check the intended signed-in account and free route in the connected browser. Use `& $bot -m jobbot authorize linkedin` only for [reviewed handoffs](../workflows/networking/delivery.md). Each message or invitation needs individual approval. |
| Paid advice | Review [provider terms and accounting](models.md). Choose a compatible model, actual prices and a budget for each desired purpose in **Models and costs**. Save the key through the hidden prompt with `& $bot -m jobbot provider-key`. Only after agreeing to costs, use `& $bot -m jobbot authorize models`. Check selected excerpts before requesting advice. |

Changing delivery permissions clears outstanding approvals. Check the exact recipient, text, channel, action and attachments again. A handoff, reserved action, click or missing reply alone cannot confirm delivery.

## 5. Activate daily operation

In **Settings → Schedules**, choose the time zone and enable only the work you want. The defaults are 08:00 for search and 10:00 for networking in the selected time zone, a ten-minute Gmail interval and an independent 09:00 Eastern SAIC review. SAIC stays manual. A due daily run can start as soon as the worker is active. Check first-day totals, limits, receipts and drafts before increasing volume.

Leave Windows signed in and the service running. See [optional start at sign-in](windows.md#optional-start-at-sign-in) for the export and review process. A powered-off or sleeping computer cannot work. After a restart check Health, new sign-in, schedule state, Gmail catch-up, expired browser claims and uncertain outcomes.

## Stop or recover

- Press **Pause**. Disable schedules in **Settings → Schedules** and remove grants in **Permissions**. To revoke a grant from a terminal use `& $bot -m jobbot disable applications`, replacing `applications` with `labels`, `email`, `linkedin` or `models` as needed. Disconnect account access at the provider if required.
- Confirm connected browser work has stopped. Use `.\jobbot.ps1 Stop` and verify Health reports offline. Stopping the worker preserves the database, grants and schedule settings.
- For an [offline restore](windows.md#backup-restore-and-updates), stop the original worker and compare recent actions against provider history. Record missing attempts and reconcile uncertain results. Use `& $bot -m jobbot --home $recovered review-restore` after the comparison. The copy stays paused. Reconnect accounts, check permissions, and resume only when ready.
