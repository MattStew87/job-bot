# Coordinate a day

Use this playbook for a daily check-in or an explicit request to run today's workflows. Work on the [connected Windows computer](../../docs/dot.md). Use the owner's requested scope, the store's calendar day and saved limits. A recap alone only needs the first and last steps.

1. Read `system_status` and `get_daily_summary`. Report the last known state if the worker is offline, paused or awaiting restore review. Stop there. Leave schedules and permissions unchanged.
2. For a requested [daily search](../discovery/README.md), use `start_daily_search`. For requested [networking](../networking/README.md), use `start_daily_networking`. At a routine check-in, reuse the scheduled runs. If a response was lost, repeat the same daily command that day. Never create an extra session to retry it.
3. Check `get_work` for up to 50 currently available items. Claim one at a time. Follow [platform research](../discovery/platforms.md), [application processing](../applications/interactive.md), [recovery](../applications/recovery.md), [contact research](../networking/README.md) or [inbox review](../inbox/README.md). Let the worker continue independent jobs. Stop on a lost lease, missing approval or limit. Save the blocker before moving on.
4. Check the saved run with `get_search_results`. Refer the owner to [Needs Answer](../applications/questions.md) for grouped questions and **Networking** for draft review. Use [delivery](../networking/delivery.md) only for explicitly approved work. Check `inbox_status` for catch-up or a connection issue. Treat stale mail as incomplete.
5. Read `get_daily_summary` again. State the date, evaluated and qualified jobs, attempts and confirmed applications, interviews and other outcomes. Report contact counts, drafts ready, sends and replies separately. Give shortfalls and known causes such as source errors, insufficient evidence or query limits. List waiting questions, holds, uncertain actions and important inbox reviews separately from today's totals. An absent run means it has not started. The available work count covers one batch.

Keep the recap brief and private. Use the recorded counts even when they fall below target. Never infer that a silent employer received an application or that an unanswered message failed. Leave the dashboard as the record. No outbound notification is required.

```mermaid
flowchart TD
  Status --> Ready{Online and active?}
  Ready -->|No| Report
  Ready -->|Yes| Scope{Run requested?}
  Scope -->|No| Report
  Scope -->|Yes| Runs[Start or reuse daily runs]
  Runs --> Work[Claim available work]
  Work --> Evidence[Read back saved results]
  Evidence -->|New item within limits| Work
  Evidence -->|Blocked or finished| Report[Recap confirmed results and waits]
```

## Guided search

Read `get_shortlist` for ranked openings. Keep each worker on one claim at a time. Delegate independent employer groups in parallel where available. Give one recap with recommended résumés, reasons for waiting, exceptions and the next owner decision. Report a usage pause and leave it in place.
