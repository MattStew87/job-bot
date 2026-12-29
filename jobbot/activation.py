"""Interactive, local owner consent with a second check before enabling effects."""

import getpass
import re
import secrets
import sys
from typing import Literal

from . import config, graph, outreach, vault
from .commands import tool
from .db import event, one, require, rows, save_setting, setting

Permission = Literal["automatic", "applications", "email", "linkedin", "models", "labels"]
DESCRIPTIONS = {
    "automatic": "Allow eligible guided jobs without individual shortlist approval. Revocations still apply.",
    "labels": "Add Gmail labels to verified mail processed during inbox checks, including initial catch-up.",
    "applications": "Allow live applications, including queued jobs, on the reviewed domains.",
    "email": "Allow Gmail to send each newly approved message and attachment.",
    "linkedin": "Allow LinkedIn message and invitation handoff after individual approval.",
    "models": "Allow paid API requests for selected evidence within the configured budgets.",
}


def terminal(phrase):
    require(sys.stdin.isatty() and sys.stdout.isatty(), "Use an interactive terminal.")
    return input(f"Type {phrase} to continue or press Enter to cancel. ")


def _review(store, db, permission):
    require(permission in DESCRIPTIONS and not setting(db, "restored"), "Review restored data first.")
    if permission == "automatic":
        require(
            setting(db, "guided", False) and config.authorized(db),
            "Enable reviewed guided applications first.",
        )
        return config.policy(db)
    if permission == "applications":
        prefs = config.preferences(db)
        require(
            prefs["roles"] and prefs["approved_hosts"] and config.approved_resume(db),
            "Review roles, permitted hosts and a résumé before enabling applications.",
        )
        return config.policy(db)
    if permission == "models":
        require(not setting(db, "guided", False), "Guided decisions require signed-in Codex.")
        require(
            setting(db, "model_settings") and vault.get(store.root, "openai"),
            "Save a provider key and budgets first.",
        )
        return config.fingerprint(setting(db, "model_settings"))
    if permission == "labels":
        mailbox = setting(db, "mailbox")
        for name in ("gmail-read", "gmail-labels"):
            saved = vault.get(store.root, name)
            require(
                mailbox and saved and saved.get("mailbox") == mailbox,
                "Connect read and label access for the same mailbox.",
            )
        return config.fingerprint(mailbox)
    if permission == "email":
        mailbox = setting(db, "mailbox")
        saved = vault.get(store.root, "gmail-send")
        require(mailbox and saved and saved.get("mailbox") == mailbox, "Connect the Gmail sender first.")
        return config.fingerprint(mailbox)
    return "linkedin"


def authorize(store, permission, confirm=terminal):
    with store.tx(write=False) as db:
        reviewed = _review(store, db, permission)
        print(DESCRIPTIONS[permission])
        if permission == "applications":
            prefs = config.preferences(db)
            print("Hosts", ", ".join(prefs["approved_hosts"]))
            print("Daily limit", prefs["daily_target"])
            print(
                "Review the selected résumé, answers, employer limits and all queued work before granting permission."
            )
        if permission == "models":
            for name, model in setting(db, "model_settings").items():
                print(
                    name,
                    model["model"],
                    f"USD {model['daily_budget_microusd'] / 1_000_000:.6f} per UTC day",
                )
    phrase = f"ENABLE {permission} {secrets.token_hex(3)}"
    require(confirm(phrase) == phrase, "Authorization cancelled.")
    with store.tx() as db:
        require(_review(store, db, permission) == reviewed, "Settings changed. Review again.")
        permissions = setting(db, "permissions", {})
        if permission == "automatic":
            save_setting(db, "automatic_applications", True)
        elif permission in {"email", "linkedin"}:
            outreach.revoke_pending(db)
            permissions["channels"] = sorted(set(config.active_channels(permissions)) | {permission})
            permissions["outreach"] = True
            save_setting(db, "send_due", 0)
        else:
            permissions[permission] = True
            if permission == "labels":
                save_setting(db, "label_state", "idle")
            if permission == "applications":
                permissions["policy"] = reviewed
                save_setting(db, "automatic_applications", False)
        save_setting(db, "permissions", permissions)
        event(db, "permission_enabled", permission)
    return {"enabled": permission}


@tool(owner=True)
def disable_permission(store, permission: Permission):
    with store.tx() as db:
        permissions = setting(db, "permissions", {})
        if permission in {"email", "linkedin"}:
            permissions["channels"] = sorted(set(config.active_channels(permissions)) - {permission})
            permissions["outreach"] = bool(permissions["channels"])
            outreach.revoke_pending(db)
        else:
            permissions.pop(permission, None)
            if permission in {"automatic", "applications"}:
                save_setting(db, "automatic_applications", False)
            if permission == "labels":
                db.execute("DELETE FROM pending_labels")
            if permission == "applications":
                permissions.pop("policy", None)
        save_setting(db, "permissions", permissions)
        event(db, "permission_disabled", permission)
    return {"disabled": permission}


def save_provider_key(store):
    require(sys.stdin.isatty() and sys.stdout.isatty(), "Use an interactive terminal.")
    value = getpass.getpass("OpenAI API key (hidden) ")
    require(re.fullmatch(r"[A-Za-z0-9_.-]{1,512}", value), "Check API key format.")
    disable_permission(store, "models")
    vault.put(store.root, "openai", {"api_key": value})
    return {"saved": True, "enabled": False}


def quarantine(db):
    save_setting(db, "automatic_applications", False)
    db.execute("DELETE FROM settings WHERE name LIKE 'usage_override:%' OR name LIKE 'usage_pause:%'")
    save_setting(db, "worker", {})
    save_setting(db, "shutdown", None)
    save_setting(db, "mail_requested", False)
    db.execute("DELETE FROM pending_labels")
    save_setting(db, "label_state", "idle")
    outreach.revoke_pending(db)
    for node in rows(
        db,
        """SELECT id,step,route FROM nodes WHERE state='running'
                        OR (step='apply' AND state IN ('ready','waiting_dot','retry'))""",
    ):
        graph.transition(
            db,
            node["id"],
            "blocked" if node["step"] == "apply" else graph.READY[node["route"]],
            reason="Restored from backup. Check external history before resuming.",
        )


def review_restore(store, confirm=terminal):
    with store.tx(write=False) as db:
        require(setting(db, "restored"), "This store is not awaiting restore review.")
        print(
            "Stop the original worker and compare all applications and messages since the backup with external history."
        )
        print(
            "Record missing attempts before resuming. Schedules and production permissions will stay off."
        )
        print(
            "Unresolved submissions",
            one(db, "SELECT count(*) FROM attempts WHERE state IN ('reserved','uncertain')")[0],
        )
        print(
            "Unresolved deliveries",
            one(db, "SELECT count(*) FROM outreach_attempts WHERE state='uncertain'")[0],
        )
    phrase = "HISTORY REVIEWED " + secrets.token_hex(3)
    require(confirm(phrase) == phrase, "Review cancelled.")
    with store.tx() as db:
        require(setting(db, "restored"), "Review already completed.")
        save_setting(db, "restored", False)
        event(db, "restore_reviewed")
    return {"reviewed": True, "paused": True}
