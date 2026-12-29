# Run Job Bot on Windows

Use a local checkout and an ordinary Windows account. Install Python 3.12, Node 22.12 or later and Chrome. The installer uses the Python launcher, then an available Python executable. Pass `-Python` with the full path to Python 3.12 on the first run if needed.

```powershell
.\jobbot.ps1 Install
.\jobbot.ps1 Verify
.\jobbot.ps1 Start
.\jobbot.ps1 Open
```

Install builds the dashboard and initializes the private database. Verify creates fresh test stores and uses simulated accounts. Start runs the worker in the background. Open launches the browser with a single-use sign-in link. The link expires in 90 seconds. Never copy it into a chat. A tab remains signed in for up to 12 hours. Use **Lock dashboard** when finished. Open again after restarting the service.

By default the worker uses `%LOCALAPPDATA%\JobBot` and `127.0.0.1:8787`. Keep the store outside Git on a local drive. To change the store or port, use the same `-DataDir` and `-Port` on every command. Two workers cannot operate on one store. A second Start on the same store and port reuses the worker. Use [activation](activation.md) to configure the search and review permissions.

## Optional start at sign-in

The owner can export an [in-memory Windows task definition](https://learn.microsoft.com/en-us/windows/win32/taskschd/taskservice-newtask).

```powershell
.\jobbot.ps1 ExportStartup
```

The private XML file contains this installation's paths and Windows user ID. The command leaves Task Scheduler unchanged. To opt in, open **Task Scheduler → Import Task**, select the returned file and review the settings. Use the current account, **Run only when user is logged on**, least privilege and a local path you trust. Keep the trigger for your own sign-in. Leave **Run with highest privileges** clear. Save only when ready. Disable or remove that entry to reverse the choice. Re-export after moving the checkout or changing the port or store.

Packaged Windows apps can redirect local app data. A task started outside the app can see an empty store at the same apparent path. Verify the physical file identity from the working installation before changing the task's data directory. After a test launch, check the worker heartbeat, saved counts and inbox checkpoint from the original installation. A responding web port alone cannot confirm that the task opened the right database.

The definition starts the foreground service in a hidden window 30 seconds after sign-in. It ignores additional starts and requests up to three restarts after failures. Its [execution time limit](https://learn.microsoft.com/en-us/windows/win32/taskschd/tasksettings-executiontimelimit) permits continuous operation. It allows operation on battery. It does not wake the computer. Logging out stops work. Windows and Dot schedules and live permissions are separate choices.

After the next sign-in, wait for the delay, run `.\jobbot.ps1 Health` and open a fresh tab. Confirm the correct store, active heartbeat, pause state and permissions. Check missed inbox events, running jobs and any uncertain deliveries before resuming. Do not repeat a possible submission or send.

## Backup, restore and updates

1. Use `.\jobbot.ps1 Backup` or **Settings** to take a checked SQLite snapshot. It includes private records and uploaded documents. Keep it in protected storage. Reconnect credentials after restoring. No routine upload is needed.
2. Use `.\jobbot.ps1 Restore -Snapshot <private-file> -Destination <new-directory>` with a new path. The command checks the snapshot and clears permissions, schedules and sign-ins before exposing the restored copy. It leaves the original untouched.
3. Stop the original worker and disable any startup entry for that store before switching. Run Start and Open with the restored `-DataDir`. Review all applications, employers, approvals and inbox activity since the snapshot. Reconcile uncertain outcomes with provider evidence. Stop if anything is missing.
4. Use `.\.venv\Scripts\python.exe -m jobbot --home <new-directory> review-restore` interactively. Review leaves work paused. Resume only when ready and grant any desired permissions separately.
5. For a source update, pause, stop the worker with `.\jobbot.ps1 Stop`, back up the correct store and check for local edits. Use `git pull --ff-only`, Install, Verify, Start and Open. The store upgrades at first access. Check settings before resuming.

The version 13 upgrade adds an empty production experience field to saved profiles. It preserves paid time, rechecks open questions and invalidates prior application permission for those profiles. Review the profile and queue before granting permission again.

## Troubleshooting

- **No worker** — Check Health, then run `.\jobbot.ps1 Serve` in a terminal for startup errors. Stop any existing worker for that store first. Keep logs private.
- **Port busy** — Choose a different port and use it consistently. Never forward, tunnel or proxy this service.
- **After a crash** — Start again. An [exclusive SQLite transaction](https://www.sqlite.org/lang_transaction.html) in a separate lock file protects the worker while leaving the main database available. Never delete a lock to force a restart. If a browser claim expired, confirm the old browser stopped before recovery.
- **Dashboard locked** — Use Open on the selected port. [Cookies can cross ports](https://www.rfc-editor.org/rfc/rfc6265#section-8.5), so each login also requires a [tab value](https://developer.mozilla.org/en-US/docs/Web/API/Window/sessionStorage). A bare localhost URL or a copied cookie cannot sign you in.
