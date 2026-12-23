# Development checks

Use synthetic data for every run. Production services and credentials belong only on the private Windows computer. Never expose the dashboard through a preview or tunnel.

## GitHub Actions

The [verification workflow](../.github/workflows/verify.yml) runs on pull requests and pushes to main with read-only repository access. It pins [checkout](https://github.com/actions/checkout/releases/tag/v7.0.1), [setup-python](https://github.com/actions/setup-python/releases/tag/v7.1.0) and [setup-node](https://github.com/actions/setup-node/releases/tag/v7.2.0) to commit IDs. Windows uses the normal PowerShell installer and installed Chrome. Ubuntu uses the cloud bootstrap and Playwright Chromium. Both run the same [verification entry point](../tools/verify.py).

The command checks Git objects in the index and HEAD, dependencies, Ruff, TypeScript, formatting, the production dashboard build, all five qualification gates, the correspondence replay and the rest of pytest. It creates an isolated test root. Production permissions and secrets are unnecessary. Check the two job summaries for the commit you intend to use.

## Reusable Codex Cloud environment

Use the [OpenAI environment guide](https://learn.chatgpt.com/docs/environments/cloud-environments) for the current interface. A passing GitHub Actions job establishes CI coverage only.

1. Open [Codex Cloud settings](https://chatgpt.com/settings/codex-cloud) and choose **Create environment**. Use private visibility. In **Repositories**, select only `MattStew87/job-bot`. Use main to prepare it. Leave credentials, custom runtime variables, forwarded ports and shared accounts empty.
2. Choose Linux with Python 3.12 and Node 22.12 or later. Use package-manager access for setup. The setup machine can use its own Chromium without a browser download. Use a checkout with its Git metadata. In the setup chat, run these commands at the repository root.

```bash
git status --short --branch
bash tools/setup_cloud.sh
.venv/bin/python -m tools.verify
```

The [bootstrap](../tools/setup_cloud.sh) accepts a Python executable through `PYTHON`. On Linux the [test launcher](../tools/chromium.py) uses an installed Chromium or Chrome when available. Set `JOB_BOT_BUNDLED_CHROMIUM=1` for setup and verification to require Playwright’s browser, as in Linux CI. If the default temporary path is inside a Git checkout, choose a private writable directory outside Git, for example `export TMPDIR=/var/tmp`. The store rejects paths under Git. It uses a project virtual environment and the locked Python and npm dependencies. For a minimal Linux image, install the [Chromium system dependencies](https://playwright.dev/python/docs/ci) with `.venv/bin/python -m playwright install-deps chromium` if the environment permits it. Repeat the checks. If browser support is unavailable, run `.venv/bin/python -m pytest -q -m 'not browser'` and record the missing coverage. Windows credential tests need a Windows runner.

3. Use `bash tools/setup_cloud.sh` as the install script in the checkout. Review the startup instructions, repository and network policy. Select **Save for future chats** or **Publish** when offered. Start a fresh task with the saved environment. Check the repository, head commit, dependency versions and `.venv/bin/python -m tools.verify` again before treating the environment as verified.
4. For pull requests, check out the requested branch, confirm its revision, rerun the bootstrap after dependency changes and inspect staged changes with `.venv/bin/python -m tools.privacy`. Use the connected repository's normal review process. Keep runtime files and test reports out of commits.
