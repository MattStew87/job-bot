# Implementation checklist

The [assignment](../IMPLEMENTATION_PLAN.md) defines the acceptance criteria. Check a phase after its isolated verification passes. Record external account checks separately.

- [x] 0. Inspect both repositories, Windows and supported integrations. Record the [design](architecture.md) and [migration inventory](migration.md).
- [x] 1. Private storage, installation, backups, publication checks and local dashboard.
- [x] 2. Resumable work, concurrent claims and the [local Dot interface](dot.md).
- [x] 3. Evidence, scoped answers, [application routing](../workflows/applications/interactive.md) and receipts. Verified in isolated Chrome and on loopback.
- [x] 4. [Daily collection](../workflows/discovery/README.md), qualification, [advisory usage](models.md) and manual employer review. Read-only checks and synthetic replays are recorded in [evaluation](evaluation.md).
- [x] 5. [Gmail](../workflows/inbox/README.md) sync, reconciliation, interviews and outcomes. Mocked OAuth and mail only.
- [x] 6. [Networking](../workflows/networking/README.md), research, holds, exact approvals and [delivery](../workflows/networking/delivery.md). Verified with isolated browser menus, fake Gmail and synthetic receipts.
- [x] 7. Dashboard interactions, [operational metrics](metrics.md), Chrome checks at 1440 and 390 pixels and automated accessibility checks on the four main views.
- [x] 8. [Offline migration](legacy-export.md), frozen [evaluations](evaluation.md), [Windows](windows.md) install and restart, private [Cloud and CI](cloud.md) verification.
- [x] 9. [Isolated daily run](evaluation.md#isolated-daily-run), [20 critical scenarios](features.md#critical-scenarios), privacy checks, synchronized commits and [activation guide](activation.md).

Production schedules, real applications, paid model calls and outbound communications stay off during development. The [readiness guide](features.md#what-runs-where) separates the completed implementation from real account, sign-in and owner approval checks.
