# Apply to a verified opening

Use when `get_work` lists an application. The goal is one eligible submission with verifiable evidence. Keep the opening ID, employer URL, saved criteria and approved résumé available on the connected computer.

1. Call `inspect_application`. Stop on a hold, skip, missing permission, previous attempt or receipt. Use `claim_application` with the job ID and a worker label. Renew with `heartbeat`. One browser owns the form.
2. Compare the title, employer, requisition and selected posting. Check for an existing application on the authorized portal. If it shows a previous submission, call `record_application_progress` with `prior_application` and stop. The owner must reconcile it. Never act on recommendations. Use [recovery](recovery.md) for changed requirements, a broken link or an unfamiliar control.
3. Use [question collection](questions.md) and `stage_resume` only for the claimed opening. If verification appears, wait for it to render. Let the user complete SMS, account challenges and CAPTCHA. Never transfer sessions or store codes. Save a verification wait if you cannot proceed.
4. Review the full form against current evidence. Call `reserve_submission` with the exact destination, job ID, token, all resolved field IDs and a true identity check. A reservation gives no permission to click.
5. Only when production applications are explicitly enabled, call `begin_dispatch` with the same claim and attempt ID. Act once before the returned expiration. If the response is missing or expired, stop.
6. Call `record_submission_evidence` with the observation. After any possible click, including a new verification screen, never retry. A reported receipt requires independent confirmation from approved mail, a verified local browser result or the owner.

Read back `inspect_application`. Report the attempt separately from an applied date and proof. The owner alone can disprove an earlier attempt after verifying the prior browser has stopped.

## Connected browser controls

For a handoff, prefer Dot’s own browser if it is available and can complete the authorized step. A staged local file, a required local session or a blocked cloud page can require the connected Windows browser. Decide before filling the form. If the browser must change, close the first one and recheck the claim and any previous attempt. Never copy a session or upload a document to a transfer service.

When the local Playwright browser hands off a script-driven form, use the connected browser with its normal page scripts and supported semantic browser controls. The local browser has closed by this point. Start on the exact HTTPS application link returned by `claim_application`, using the saved posting link to check identity when needed. A different destination requires owner review before filling, uploading or submitting.

1. Take a current DOM or accessibility snapshot after the initial form renders. Read the employer, title, requisition, application steps and terms. Restrict actions to this opening's form. Ignore adjacent recommendations, recruiter messages, profile edits and account settings.
2. Prefer Playwright locators for labels and accessible roles. Use the actual input labels, select options, radio and checkbox groups, dialog names and button labels. Scope locators to the selected application form or dialog and confirm that each intended control is unique and visible. Read the actual expanded options for a custom dropdown, including ARIA combobox and listbox controls.
3. After filling an evidence-backed value, selecting an option or opening a section, take another snapshot. Collect newly visible questions with `get_candidate_context`, including their conditions. Read-only steps and explicitly identified intermediate controls may proceed under the same active claim. Send answers and the staged PDF only to the approved opening. Keep optional marketing or unrelated profile actions untouched. Check each button's purpose before clicking. A control that could finish or send the application must wait for dispatch permission.
4. If reliable semantic controls are unavailable, use the connected computer's supported visual controls on the same verified form. Inspect the screen again after each action. Stop for user verification, new personal commitments, an unverified destination or a page whose meaning remains unclear. Avoid repeated blind clicks or modifying the page's validation rules.
5. At the last safe step, inspect the current form or review page, check entered answers against their evidence and verify the staged résumé and destination. Call `reserve_submission` and `begin_dispatch` as above. Click the identified final control once. Inspect the resulting page and save the observation with `record_submission_evidence`; keep it awaiting confirmation until an independent receipt or owner verification is recorded.

If the live browser or visual controls are unavailable, release the browser and save a technical blocker. An access denial, expired session, verification screen or unavailable render does not establish that an opening is closed.

```mermaid
flowchart LR
  Claim --> Identity --> Evidence --> Reserve --> Dispatch
  Identity --> Recovery
  Evidence --> Wait
  Dispatch --> Unconfirmed --> Receipt
```
