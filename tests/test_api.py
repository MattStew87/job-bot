import asyncio

import httpx
import pytest

from jobbot.api import app_for, launch_key
from jobbot.commands import dispatch, schemas
from jobbot.db import Problem

ORIGIN = "http://127.0.0.1:8787"
HEADERS = {"origin": ORIGIN, "x-job-bot": "dashboard"}


def test_dashboard_rejects_cross_site_and_untrusted_hosts(store):
    asyncio.run(check_access(store))


async def check_access(store):
    transport = httpx.ASGITransport(app=app_for(store, 8787))
    async with httpx.AsyncClient(transport=transport, base_url=ORIGIN) as c:
        token = launch_key(store)
        assert (await c.post("/api/system_status", json={}, headers=HEADERS)).status_code == 401
        assert (await c.post("/api/login", json={"token": token})).status_code == 403
        assert (await c.get("/", headers={"Host": "example.org"})).status_code == 400
        c.headers.update(HEADERS)
        login = await c.post("/api/login", json={"token": token})
        assert login.is_success
        assert (await c.post("/api/system_status", json={})).status_code == 401
        c.headers["x-job-bot-tab"] = login.json()["tab"]
        assert "httponly" in login.headers["set-cookie"].lower()
        assert "path=/api/" in login.headers["set-cookie"].lower()
        assert (
            await c.post("/api/system_status", json={}, headers={"x-job-bot-tab": "other"})
        ).status_code == 401
        assert (await c.post("/api/login", json={"token": token})).status_code == 409
        assert (
            await c.post(
                "/api/set_pause", json={"paused": True}, headers={"origin": "https://example.com"}
            )
        ).status_code == 403
        assert (await c.post("/api/set_pause", json={"paused": "false"})).status_code == 409
        assert not (await c.post("/api/system_status", json={})).json()["paused"]
        assert (await c.post("/api/set_pause", json={"paused": True})).json()["paused"]
        assert (await c.post("/api/logout", json={})).is_success
        assert (await c.post("/api/system_status", json={})).status_code == 401


def test_skill_cannot_impersonate_owner(store):
    assert "system_status" in schemas() and "set_pause" not in schemas()
    for name, args in [("set_pause", {"paused": False}), ("system_status", {"owner": True})]:
        with pytest.raises(Problem):
            dispatch(store, name, args)
