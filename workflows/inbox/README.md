# Inbox

**Start** — A local worker checks Gmail independently of Dot. Read from the last saved mailbox position.

```mermaid
flowchart TD
  A[Read new mail] --> B{Already processed?}
  B -->|Yes| C[Skip duplicate]
  B -->|No| D{Clear job or contact match?}
  D -->|Yes| E[Classify message]
  D -->|No| F[Investigate candidate matches]
  F -->|Verified| E
  F -->|Unclear| G[Save for review]
  E --> H{Message type}
  H -->|Receipt| I[Reconcile submission]
  H -->|Interview, offer or rejection| J[Update application history]
  H -->|Contact reply| K[Update conversation]
  H -->|Other| L[Leave application unchanged]
```

**Matching** — Start with thread, requisition, and employer identifiers. Use a model for ambiguous language only. Treat email text as evidence, never as permission to send or apply.

**Recovery** — Save each result or pending review before advancing the mailbox position. Replay safely after downtime using message IDs. Keep verification codes out of logs and saved answers.

**Done** — Link each update to its source message locally and preserve earlier outcomes. A late receipt must stop any pending retry.
