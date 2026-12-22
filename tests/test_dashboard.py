import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from urllib.request import urlopen

import pytest
from playwright.sync_api import expect, sync_playwright

from jobbot.api import launch_key
from jobbot.db import save_setting, setting
from jobbot.system import system_status

pytestmark = pytest.mark.browser


@contextmanager
def running(store):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(
        [sys.executable, "-m", "jobbot", "--home", str(store.root), "--port", str(port), "serve"]
    )
    try:
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            assert process.poll() is None, "Server stopped before reaching its readiness check."
            try:
                with urlopen(origin + "/health", timeout=1) as response:
                    if response.status == 200 and system_status(store)["worker"] == "online":
                        break
            except OSError:
                pass
            time.sleep(0.1)
        else:
            pytest.fail("Worker failed to start")
        yield origin
    finally:
        with store.tx() as db:
            save_setting(db, "shutdown", setting(db, "worker", {}).get("id"))
        try:
            assert process.wait(timeout=15) == 0
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=10)
            pytest.fail("Server failed to stop")


@pytest.fixture
def dashboard(store):
    with running(store) as origin, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome" if os.name == "nt" else None)
        context = browser.new_context(service_workers="block")
        context.route(
            "**/*",
            lambda route: (
                route.continue_() if route.request.url.startswith(origin + "/") else route.abort()
            ),
        )
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(error.name))
        page.goto(origin + "/#login=" + launch_key(store))
        expect(page.get_by_role("heading", name="Overview", exact=True)).to_be_visible()
        assert "login=" not in page.url
        yield page
        browser.close()
        assert not errors


def test_authenticated_dashboard_pause(dashboard, store):
    dashboard.get_by_role("button", name="Pause", exact=True).click()
    expect(dashboard.get_by_role("button", name="Resume", exact=True)).to_be_visible()
    assert system_status(store)["paused"]
    dashboard.reload()
    expect(dashboard.get_by_role("button", name="Resume", exact=True)).to_be_visible()
