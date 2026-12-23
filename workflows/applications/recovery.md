# Investigate an application

Use for an available recovery action. Recover the exact role without repeating an external action. Inputs are the job ID, the latest checkpoint and the blocker.

1. Read `inspect_application` and check for receipts. If an attempt exists, stop and let the owner reconcile. A blocked browser needs owner confirmation that the previous session stopped.
2. Use `claim_application` for a released application or `claim_task` for a read-only investigation. Inspect the employer posting and selected role. Check the actual apply link, visible controls, labels, descriptions and late verification prompts. Compare the exact requisition with the saved identity.
3. For a verified route, resume [application processing](interactive.md) under the same live claim. A changed destination needs owner review. Keep platform restrictions separate from closure. Never infer closure from a login, rate limit or blocked request.
4. Close the browser before releasing ownership. Use `record_application_progress` with a specific sanitized blocker for technical, restricted or employer-verified closed results. General investigations end with `report_task` and a short evidence note.

When a local form contains terms outside the recognized questions or asks for verification before submission, the local browser closes. A connected task can take a fresh claim and open the verified link. Read all conditions and get an answer for each new commitment. Let the owner complete any challenge in that connected session. If a challenge follows a possible submission, check the portal and inbox for an existing application. Never reopen the form to submit it again.

After three failed recoveries stop for review. Never override a skipped job, referral hold, unknown qualification or expired lease. Check the saved blocker or new checkpoint before moving on.

```mermaid
flowchart LR
  Inspect --> Attempt{Prior attempt?}
  Attempt -->|yes| Reconcile
  Attempt -->|no| Claim --> Diagnose
  Diagnose --> Resume
  Diagnose --> Blocker
```
