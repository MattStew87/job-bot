# How Job Bot resumes work

A single Windows account owns the private store. The CLI, local FastAPI dashboard, worker and connected computer skill use the same Python commands. Only the dashboard and local owner commands can make personal decisions. Queue input, page text, model results and mail never grant permission.

## Durable work

A run has a unique trigger key, graph version, budget and control state. A node identifies its run, subject, step, dependencies, route, checkpoint and wait reason. The scheduler fans out independent sources and joins finished results. Each application continues separately. SQLite owns the transitions, so a local restart needs no second scheduler or checkpoint store.

Each writer opens its own connection. A short immediate transaction checks the lease token and expiration, records the result, advances the graph and appends history. All network and browser operations run outside write transactions. An expired lease allows another worker to read the checkpoint. A browser handoff requires the previous owner to stop.

## Effects and evidence

A job has posting aliases and one application history. A worker can prepare answers with evidence. Saving an unresolved question, releasing a hold and authorizing a submission are different actions. Recheck eligibility, permissions, holds, employer caps, active claims and previous attempts at the last safe point.

Reserve the effect before an external write. The one caller that changes a reservation to uncertain may dispatch once. Never replay an uncertain write. A click or a timeout leaves the application awaiting confirmation. A fresh matching receipt can close it during a pause. Outreach also requires a human approval bound to the exact recipient, channel, action, text and attachment contents.

The [posting review](../workflows/discovery/README.md#resolve-a-qualification) binds a confirmation to one opening, its current terms and the reviewed policy. Changes retire outdated confirmations or take them out of scope. A corrected opening keeps its aliases, history and referral hold. Exact profile answers are checked again after an edit. The dashboard may reuse a score when the inputs and grading version match. Claims, reservations and dispatches always evaluate current eligibility.

The owner dashboard signs in with a one-use launch link, an HTTP-only cookie and a separate value held by the tab. The CLI exposes a smaller [connected-task interface](dot.md). Its tool list limits normal task operations. A process with unrestricted access to the Windows account could read the private files directly. Grant computer access only to trusted tasks. Windows protects provider credentials with DPAPI. The SQLite file and its backups contain readable private records.

## Integration limits

[OpenAI's Dot guide](https://help.openai.com/en/articles/20001530-getting-started-with-your-dot) describes optional connected computer access. A local skill can pull work in a Windows task. The worker does not depend on a cloud browser reaching loopback, a private Dot API or a transferred browser profile. [Local skill discovery](https://learn.chatgpt.com/docs/build-skills) and [authentication](https://learn.chatgpt.com/docs/auth) are separate from API billing.

The source checkout contained documentation only. The Windows capability check found Python 3.12 with SQLite, Node 22, PowerShell, Task Scheduler and installed Chromium browsers. Local file access and a signed-in GitHub connector do not establish Dot access, employer sign-in, scheduled execution after shutdown or Gmail consent.

## Guided decisions

The [guided workflow](guided.md) adds an isolated Codex App Server client to the Windows worker. SQLite owns jobs, evidence, queue leases, approvals and effects. The SDK receives one bounded question or batch at a time. It never owns the browser. Dot coordinates requests and exceptions through the same commands as the dashboard. An independent mail worker can continue while ranking waits for usage to reset.
