# How Job Bot resumes work

A single Windows account owns the private store. The CLI, local FastAPI dashboard, worker and connected computer skill use the same Python commands. Only the dashboard and local owner commands can make personal decisions. Queue input, page text, model results and mail never grant permission.

## Durable work

A run has a unique trigger key, graph version, budget and control state. A node identifies its run, subject, step, dependencies, route, checkpoint and wait reason. The scheduler fans out independent sources and joins finished results. Each application continues separately. SQLite owns the transitions, so a local restart needs no second scheduler or checkpoint store.

Each writer opens its own connection. A short immediate transaction checks the lease token and expiration, records the result, advances the graph and appends history. All network and browser operations run outside write transactions. An expired lease allows another worker to read the checkpoint. A browser handoff requires the previous owner to stop.

## Effects and evidence

A job has posting aliases and one application history. A worker can prepare answers with evidence. Saving an unresolved question, releasing a hold and authorizing a submission are different actions. Recheck eligibility, permissions, holds, employer caps, active claims and previous attempts at the last safe point.

Reserve the effect before an external write. The one caller that changes a reservation to uncertain may dispatch once. Never replay an uncertain write. A click or a timeout leaves the application awaiting confirmation. A fresh matching receipt can close it during a pause. Outreach also requires a human approval bound to the exact recipient, channel, action, text and attachment contents.

## Integration limits

[OpenAI's Dot guide](https://help.openai.com/en/articles/20001530-getting-started-with-your-dot) describes optional connected computer access. A local skill can pull work in a Windows task. The worker does not depend on a cloud browser reaching loopback, a private Dot API or a transferred browser profile. [Local skill discovery](https://learn.chatgpt.com/docs/build-skills) and [authentication](https://learn.chatgpt.com/docs/auth) are separate from API billing.

The source checkout contained documentation only. The Windows capability check found Python 3.12 with SQLite, Node 22, PowerShell, Task Scheduler and installed Chromium browsers. Local file access and a signed-in GitHub connector do not establish Dot access, employer sign-in, scheduled execution after shutdown or Gmail consent.
