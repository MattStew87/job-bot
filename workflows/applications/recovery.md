# Investigate an application

Use for an available recovery action. Recover the exact role without repeating an external action. Inputs are the job ID, the latest checkpoint and the blocker.

1. Read `inspect_application` and check for receipts. If an attempt exists, stop and let the owner reconcile. A blocked browser needs owner confirmation that the previous session stopped.
2. Use `claim_application` for a released application or `claim_task` for a read-only investigation. Inspect the employer posting and selected role. Check the actual apply link, visible controls, labels, descriptions and late verification prompts. Compare the exact requisition with the saved identity.
3. For a verified route, resume [application processing](interactive.md) under the same live claim. A changed destination needs owner review. Keep platform restrictions separate from closure. Never infer closure from a login, rate limit or blocked request.
4. Close the browser before releasing ownership. Use `record_application_progress` with a specific sanitized blocker for technical, restricted or employer-verified closed results. General investigations end with `report_task` and a short evidence note.

When a local form contains executable scripts, terms outside the recognized questions or a verification prompt before submission, the local browser closes. A connected task can take a fresh claim and open the verified link. Use the [connected browser controls](interactive.md#connected-browser-controls) to inspect the live rendered form and adapt to later steps. Read all conditions and get an answer for each new commitment. Let the owner complete any challenge in that connected session. If a challenge follows a possible submission, check the portal and inbox for an existing application. Never reopen the form to submit it again.

After three failed recoveries stop for review. Never override a skipped job, referral hold, unknown qualification or expired lease. Check the saved blocker or new checkpoint before moving on.

**Overview → Awaiting confirmation** shows possible submissions. Keep them read-only and look for the employer’s confirmation. Never submit again to test whether an application went through. A job with conflicting mail stays blocked until the evidence is reconciled.

## Correct a posting

Open **Overview → Queue blockers** to see why a queued job cannot start. Resolve the indicated permission, destination, eligibility, correspondence or employer limit. Leave application permission off during development. The same checks run again when claiming, reserving and dispatching.

For a broken link or missing terms, bring the verified details to the owner for a posting repair through the local backend. The owner must verify the company, title, requisition and exact links against the employer. Keep the existing requisition. For a suspected repost, compare prior applications before marking it distinct. A different opening needs its own record.

Check **History** after the repair. The repair keeps the old links for duplicate detection and clears earlier qualification confirmations. A networking hold stays in force. An interrupted browser requires confirmation that it stopped. No edit can reopen an uncertain or confirmed submission. A corrected opening needs a new assessment and destination review. Any unresolved form questions return to **Needs answer**.

```mermaid
flowchart LR
  Inspect --> Attempt{Prior attempt?}
  Attempt -->|yes| Reconcile
  Attempt -->|no| Claim --> Diagnose
  Diagnose --> Resume
  Diagnose --> Blocker
```
