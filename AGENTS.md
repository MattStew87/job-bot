# Working on Job Bot

This repository is public. Keep runtime data outside the checkout. Use synthetic fixtures. Keep production actions disabled unless the owner explicitly authorizes activation.

- Start with [the implementation checklist](docs/progress.md) and [the architecture](docs/architecture.md).
- Use the [connected task guide](docs/dot.md) and [daily briefing](workflows/reporting/README.md) for coordination.
- Follow the relevant [application](workflows/applications/README.md), [inbox](workflows/inbox/README.md) or [networking](workflows/networking/README.md) workflow.
- Check [migration decisions](docs/migration.md) before porting a legacy feature.
- Use SQLite transactions for live workflow state. Markdown records the contracts and verification steps.
- Test the affected path on a temporary store. Inspect the staged diff and run the privacy scan before every public commit.
