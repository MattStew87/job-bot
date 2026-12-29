# Applications

Use the [interactive application](interactive.md), [recovery](recovery.md) and [question collection](questions.md) playbooks for claimed work. Playwright is the first route for recognized Greenhouse, Ashby and Lever postings on owner-approved hosts, as well as additional hosts listed in the local form preferences. The local browser handles verified native forms at the exact saved HTTPS destination with page scripts disabled and redirects blocked. A host explicitly preferred for Dot uses the connected route from the start. Executable scripts, changed layouts and unfamiliar controls go to Dot for live browser inspection.

**Start** — Dot starts a search with the saved criteria and a batch limit. Load the approved résumé, answer library, and application permissions locally.

```mermaid
flowchart TD
  A[Dot starts search] --> B[Read job feeds]
  A --> C[Dot searches career sites]
  B --> D[Combine and deduplicate]
  C --> D
  D --> E{Eligible and authorized?}
  E -->|No| F[Skip or hold]
  E -->|Yes| G[Claim job and inspect form]
  G --> H{What is missing?}
  H -->|Technical step| I[Dot investigates]
  I -->|Resolved| G
  I -->|Still blocked| J[Save blocker and continue other jobs]
  H -->|Personal facts| K[Group questions for review]
  K -->|Answers saved| G
  H -->|Nothing| L[Recheck permissions and reserve submission]
  L --> M[Submit once]
  M --> N{Receipt found?}
  N -->|Yes| O[Record Applied]
  N -->|No| P[Hold for inbox or portal confirmation]
```

**Handoff** — Allow one worker per job. Transfer ownership before Dot takes over. Preserve employer limits, referral holds, and duplicate checks.

**Needs Answer** — Collect all reachable questions across jobs. Combine only equivalent questions with the same scope. Later pages may reveal more. Keep time-sensitive verification separate.

**Recovery** — Stop repeated attempts that make no progress. Save the failed step and resume only after something changes. Reconcile an uncertain submission before any retry.

**Done** — Record the employer receipt or matching confirmation email with the job. A click alone leaves it unconfirmed.

## Guided mode

Read `get_shortlist`. The owner reviews jobs in the local dashboard. Use `queue_approved_jobs` only on a request to proceed. The worker checks trust, destination, limits, current approval and the exact PDF again before any submission. It uses saved facts first and can compose supported written answers. Bring unknown facts and sensitive choices to the owner. Use the [interactive handoff](interactive.md) only after the worker closes its browser.
