import socket
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from jobbot.db import Store


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    if config.option.basetemp is None:
        workspace = TemporaryDirectory(prefix="job-bot-tests-")
        config.add_cleanup(workspace.cleanup)
        config.option.basetemp = str(Path(workspace.name) / "cases")


@pytest.fixture
def linkedin_domain(monkeypatch):
    monkeypatch.setattr("jobbot.mail_rules._LINKEDIN_DOMAIN", "linkedin.test")


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setenv("JOB_BOT_HOME", str(tmp_path / "test-store"))
    original = socket.socket.connect

    def local_only(sock, address):
        if isinstance(address, tuple) and address[0] not in {"127.0.0.1", "::1", "localhost"}:
            raise AssertionError("A test tried to reach an external service.")
        return original(sock, address)

    monkeypatch.setattr(socket.socket, "connect", local_only)


@pytest.fixture
def store():
    return Store()


@pytest.fixture(scope="module")
def chromium():
    from playwright.sync_api import sync_playwright

    from tools.chromium import options

    with sync_playwright() as engine:
        with engine.chromium.launch(
            **options(),
            args=["--disable-background-networking", "--disable-component-update", "--no-first-run"],
        ) as instance:
            yield instance
