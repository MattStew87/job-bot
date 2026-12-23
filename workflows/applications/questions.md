# Collect every reachable question

Use when a claimed form reveals new fields. Collect the visible prompt, separate description, enabled choices, control type and a stable field ID. Keep the job ID and current token with the task.

1. Exclude sign-in, verification and password controls. For a short label such as Yes, include the statement and every extra condition.
2. Call `get_candidate_context` with the fields. Use the returned evidence for this claim only. Keep coding projects, professional work and production use separate for each tool. A job's length alone cannot prove how long someone used a tool. A corrected citation must still support the value.
3. Fill supported answers. Check again for conditional questions until there are no new controls. Never promote a suggestion to an answer. Leave unknowns, new commitments and unsupported durations for the owner.
4. If any answers are missing, close the browser and use `record_application_progress` with `questions`. The dashboard groups compatible questions. The owner chooses scope and approves the actual answer. Resume from a fresh claim after all are resolved.
5. If all answers are supported, return the reviewed field IDs to [application processing](interactive.md). Use [recovery](recovery.md) when the field identity is ambiguous.

Check for either an explicit evidence reference per answer or a saved Needs answer state. Do not include the answers in a public report.

For longer answers, the owner can [select evidence for a draft](../../docs/models.md#review-a-specific-item). In a group, select the opening first. Each opening has its own suggestion and citations. If reusing an answer, check that it fits every selected role.

Saving the profile rechecks open questions against exact fields and the approved work-status preference. Removing a supporting value can reopen a question. Specific conditions and mismatched choices stay for review. Changes to the profile disable live application permission. Review the queue before enabling it again.

```mermaid
flowchart LR
  Observe --> Retrieve --> Fill --> More{New fields?}
  More -->|yes| Observe
  More -->|no| Review --> Owner
  Review --> Ready
```
