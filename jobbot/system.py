from .commands import tool
from .config import active_channels, authorized
from .db import event, now, one, require, rows, save_setting, setting, verify
from .scheduler import local_time, schedule


@tool()
def system_status(store):
    with store.tx(write=False) as db:
        heartbeat = setting(db, "worker", {})
        permissions = setting(db, "permissions", {})
        return {
            "worker": "online" if heartbeat.get("at", 0) > now() - 30 else "offline",
            "heartbeat": heartbeat.get("at"),
            "day": local_time(schedule(db), "daily").date().isoformat(),
            "guided": setting(db, "guided", False),
            "automatic": authorized(db) and setting(db, "automatic_applications", False),
            "paused": setting(db, "paused", False),
            "restored": setting(db, "restored", False),
            "schema": one(db, "PRAGMA user_version")[0],
            "permissions": {
                "applications": authorized(db),
                "outreach": permissions.get("outreach") is True,
                "channels": active_channels(permissions),
                "labels": permissions.get("labels") is True,
                "models": permissions.get("models") is True,
            },
            "connections": {
                k: (store.root / f"{k}.dpapi").is_file()
                for k in ("gmail-read", "gmail-send", "gmail-labels", "openai")
            },
        }


@tool(owner=True)
def set_pause(store, paused: bool):
    with store.tx() as db:
        require(paused or not setting(db, "restored"), "Review restored data before you resume.")
        save_setting(db, "paused", paused)
        event(db, "paused" if paused else "resumed")
    return system_status(store)


@tool(owner=True)
def recent_activity(store):
    with store.tx(write=False) as db:
        return rows(db, "SELECT id,at,kind,subject FROM events ORDER BY id DESC LIMIT 30")


@tool(owner=True)
def create_backup(store):
    return {"name": store.backup().name}


def check_database(store):
    with store.tx(write=False) as db:
        verify(db)
    return {"integrity": "ok", **system_status(store)}
