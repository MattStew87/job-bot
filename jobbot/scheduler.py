from datetime import UTC, datetime, time, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field

from .commands import Input, tool
from .db import event, require, save_setting, setting

Time = Annotated[str, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]


class Schedules(Input):
    daily: bool = False
    daily_time: Time = "08:00"
    timezone: str = "local"
    platforms: list[Literal["linkedin", "indeed", "wellfound", "handshake"]] = []
    saic: bool = False
    saic_time: Time = "09:00"
    saic_min_score: int = Field(75, ge=0, le=100)
    networking: bool = False
    networking_time: Time = "10:00"
    inbox: bool = False
    inbox_minutes: int = Field(10, ge=2, le=1440)


def schedule(db):
    return Schedules.model_validate(setting(db, "schedules", {}))


def local_time(config, kind, at=None):
    at = at or datetime.now(UTC)
    tz = "America/New_York" if kind == "saic" else config.timezone
    return at.astimezone(None if tz == "local" else ZoneInfo(tz))


def period(db, ago=0, *, at=None):
    config = schedule(db)
    today = local_time(config, "daily", at).date() - timedelta(days=ago)
    zone = None if config.timezone == "local" else ZoneInfo(config.timezone)
    start = datetime.combine(today, time.min, tzinfo=zone)
    return {
        "date": today.isoformat(),
        "begin": int(start.timestamp()),
        "end": int((start + timedelta(days=1)).timestamp()),
    }


@tool(owner=True)
def get_schedules(store):
    with store.tx(write=False) as db:
        return schedule(db).model_dump()


@tool(owner=True)
def save_schedules(store, schedules: Schedules):
    try:
        local_time(schedules, "daily")
    except (ValueError, ZoneInfoNotFoundError):
        require(False, "Use local or an IANA time zone.")
    with store.tx() as db:
        save_setting(db, "schedules", schedules.model_dump())
        event(db, "schedules_updated")
    return schedules.model_dump()


def due(store, *, at=None):
    from .discovery import start_search
    from .network import daily

    launched = []
    with store.tx() as db:
        if setting(db, "paused") or setting(db, "restored"):
            return []
        config = schedule(db)
        for kind in ("daily", "saic", "networking"):
            if not getattr(config, kind) or (
                kind != "networking" and not setting(db, "preferences", {}).get("roles")
            ):
                continue
            current = local_time(config, kind, at)
            if current.strftime("%H:%M") >= getattr(config, kind + "_time"):
                day = current.date().isoformat()
                result = daily(db, day) if kind == "networking" else start_search(db, kind, day)
                if result["created"]:
                    launched.append(result)
    return launched
