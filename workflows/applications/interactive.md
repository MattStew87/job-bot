# Apply to a verified opening

Use when `get_work` lists an application. The goal is one eligible submission with verifiable evidence. Keep the opening ID, employer URL, saved criteria and approved résumé available on the connected computer.

1. Call `inspect_application`. Stop on a hold, skip, missing permission, previous attempt or receipt. Use `claim_application` with the job ID and a worker label. Renew with `heartbeat`. One browser owns the form.
2. Compare the title, employer, requisition and selected posting. Check for an existing application on the authorized portal. If it shows a previous submission, call `record_application_progress` with `prior_application` and stop. The owner must reconcile it. Never act on recommendations. Use [recovery](recovery.md) for changed requirements, a broken link or an unfamiliar control.
3. Use [question collection](questions.md) and `stage_resume` only for the claimed opening. If verification appears, wait for it to render. Let the user complete SMS, account challenges and CAPTCHA. Never transfer sessions or store codes. Save a verification wait if you cannot proceed.
4. Review the full form against current evidence. Call `reserve_submission` with the exact destination, job ID, token, all resolved field IDs and a true identity check. A reservation gives no permission to click.
5. Only when production applications are explicitly enabled, call `begin_dispatch` with the same claim and attempt ID. Act once before the returned expiration. If the response is missing or expired, stop.
6. Call `record_submission_evidence` with the observation. After any possible click, including a new verification screen, never retry. A reported receipt requires independent confirmation from approved mail, a verified local browser result or the owner.

Read back `inspect_application`. Report the attempt separately from an applied date and proof. The owner alone can disprove an earlier attempt after verifying the prior browser has stopped.

```mermaid
flowchart LR
  Claim --> Identity --> Evidence --> Reserve --> Dispatch
  Identity --> Recovery
  Evidence --> Wait
  Dispatch --> Unconfirmed --> Receipt
```
