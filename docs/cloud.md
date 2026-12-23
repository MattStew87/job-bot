# Test a change in Codex Cloud

Use the private **job-bot** environment for development with synthetic data. Only the Windows installation should have a profile, employer sign-ins, Gmail access or live permissions. Keep the local dashboard off forwarded ports and VPNs.

## Start a fresh task

Choose **New chat → Location** and search for **job-bot**. Use the selected repository and check the revision before making changes. In a clean checkout of main, run the following commands. For a pull request, use the intended branch and revision instead.

```bash
set -eu
cd /workspace/job-bot
export TMPDIR=/var/tmp
export npm_config_cache=/workspace/.jobbot-npm
git status --short --branch
git fetch origin main
git merge --ff-only origin/main
git rev-parse HEAD
.venv/bin/python -m tools.verify
```

If the checkout has edits, preserve them before updating. Run `bash tools/setup_cloud.sh` first if dependencies changed. A task uses its own working files. Saving the environment preserves the prepared setup separately from publishing any code changes.

## Reproduce the environment

1. In [Codex Cloud settings](https://chatgpt.com/settings/codex-cloud) choose Linux, Python 3.12 and Node 22.12 or later. Set **Who can use → Only me**. Select only `MattStew87/job-bot`, initially on main.
2. In **Network access** leave unrestricted access off, allow package manager domains and enable **Limit Git access to selected repositories**. Leave extra domains empty, Tailscale disabled and secrets, variables and identity providers unset. This policy applies to the environment. The [package preset and Git restriction](https://learn.chatgpt.com/docs/environments/cloud-environments#limit-github-repository-access) are separate. With the restriction on, the GitHub connector is unavailable in these chats. Use terminal Git for the selected repository.
3. Use the install script below. The [bootstrap](../tools/setup_cloud.sh) installs the locked project dependencies, checks the [Chromium launcher](../tools/chromium.py) and builds the dashboard. The temporary directory must be outside Git.

```bash
set -eu
cd /workspace/job-bot
export TMPDIR=/var/tmp
export npm_config_cache=/workspace/.jobbot-npm
bash tools/setup_cloud.sh
```

4. Configure the start instructions to run `.venv/bin/python -m tools.verify` with the same directory and exports. Check the clean tree and test results, review visibility and network settings, then publish privately. Verify again in a new task.
5. Linux uses an installed Chromium when available. To require Playwright Chromium, set `JOB_BOT_BUNDLED_CHROMIUM=1` during both setup and verification. Minimal Linux images may require [Chromium system dependencies](https://playwright.dev/python/docs/ci). If a browser is unavailable, report that gap separately. The Windows job covers platform-specific behavior.

## Prepare a pull request

- Start from the reviewed base commit. For an existing pull request, fetch and inspect its head, then run the full checks. Review dependency and workflow changes before executing untrusted code.
- Stage only intended sources. Check `git diff --cached --check`, read `git diff --cached` and run `.venv/bin/python -m tools.privacy`. Keep all generated data and reports outside the patch.
- Read access does not prove write access. In the restricted environment, checkout and fast-forward worked. Dry-run pushes to main and a new branch returned HTTP 403. Keep the restriction and credentials unchanged.
- If the terminal cannot publish, export the reviewed source changes with `git diff --cached --binary --output=/var/tmp/job-bot.patch HEAD`. Transfer only that reviewed patch to the Windows developer through a private file handoff. In a clean Windows branch at the same base, inspect the patch and run `git apply --check $patch` before `git apply --index $patch`. Inspect the staged diff and run `.\jobbot.ps1 Verify`. Commit the verified changes, scan `HEAD`, then use the developer's authorized Windows Git connection to push the branch and open the pull request. Never copy a Windows SSH key into the environment.

## GitHub Actions

The [workflow](../.github/workflows/verify.yml) runs on pull requests and pushes to main with read-only repository access. It pins [checkout](https://github.com/actions/checkout/releases/tag/v7.0.1), [setup-python](https://github.com/actions/setup-python/releases/tag/v7.1.0) and [setup-node](https://github.com/actions/setup-node/releases/tag/v7.2.0) to commits. Windows uses PowerShell and installed Chrome. Ubuntu uses the cloud bootstrap and Playwright Chromium.

Both run [the same checks](../tools/verify.py) on isolated stores. The suite checks the index and committed files for privacy risks, verifies dependencies, runs Ruff, TypeScript and formatting checks, builds the frontend and exercises the application, browser and [evaluation cases](evaluation.md). Check both jobs for the exact commit before merging.
