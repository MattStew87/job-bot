import threading
import time

from factory import configured, enable, posting, queued

from jobbot import (
    applications,
    browser,
    discovery,
    graph,
    inbox,
    jobs,
    readers,
    scheduler,
    sources,
    system,
)
from jobbot.db import Store, save_setting
from jobbot.worker import Worker


def until(predicate):
    deadline = time.monotonic() + 10
    while not predicate():
        assert time.monotonic() < deadline
        time.sleep(0.05)


def test_worker_paused_restart_and_dot_down_do_not_drop_local_work(store, monkeypatch):
    configured(store, active=False)
    with store.tx() as db:
        save_setting(db, "catalog_loaded", True)
    sources.save_source(
        store, sources.Source(kind="lever", locator="test", name="Sample", enabled=True, trusted=True)
    )
    with store.tx() as db:
        run, _ = graph.start(db, "supplement", "example", {})
        graph.add(db, run, "supplement", "linkedin", route="dot")
    search = discovery.start_daily_search(store)
    system.set_pause(store, True)
    reads = []

    def fetch(source):
        reads.append(source["name"])
        return [posting()]

    monkeypatch.setattr(readers, "fetch_source", fetch)
    worker = Worker(Store(store.root))
    worker.start()
    try:
        until(lambda: system.system_status(store)["worker"] == "online")
        assert reads == [] and system.system_status(store)["paused"]
        assert discovery.get_search_results(store, search["id"])["status"] == "active"
        system.set_pause(store, False)
        until(lambda: discovery.get_search_results(store, search["id"])["status"] == "complete")
        assert reads == ["Sample"]
        job = discovery.get_search_results(store, search["id"])["jobs"][0]
        assert job["route"] == "ready"
        assert applications.inspect_application(store, job["job_id"])["stage"] == "ready"
        assert [x["step"] for x in graph.get_work(store)] == ["supplement"]
    finally:
        worker.stop()
    assert system.system_status(store)["worker"] == "offline"


def test_worker_must_have_specific_live_permission_and_an_exclusive_claim(store, monkeypatch):
    configured(store, active=False, route="browser")
    first = queued(store)
    second = queued(store, 348)
    jobs.skip_job(store, second)
    opened = []
    closing = threading.Event()

    def launch(store, lease):
        opened.append(lease["subject"])
        closing.wait(timeout=4)
        return applications.record_application_progress(
            store, first, lease["token"], "technical", "Layout changed."
        )

    monkeypatch.setattr(browser, "launch", launch)
    worker = Worker(store)
    worker.start()
    try:
        until(lambda: system.system_status(store)["worker"] == "online")
        assert not opened
        enable(store)
        until(lambda: opened)
        assert opened == [first]
        assert not graph.get_work(store)
        closing.set()
        until(lambda: bool(graph.get_work(store)))
        assert applications.inspect_application(store, first)["stage"] == "recovery"
        assert len(opened) == 1
    finally:
        closing.set()
        worker.stop()


def test_mail_poll_has_its_own_capacity_while_the_only_search_slot_waits(store, monkeypatch):
    configured(store, active=False, workers=1)
    with store.tx() as db:
        save_setting(db, "catalog_loaded", True)
    sources.save_source(store, sources.Source(kind="lever", locator="test", name="Sample", enabled=True))
    reading, release = threading.Event(), threading.Event()

    def slow(source):
        reading.set()
        release.wait(timeout=10)
        return []

    class Mailbox:
        mailbox = "candidate@example.test"

        def sync(self, cursor, **kwargs):
            yield [], {"phase": "history", "history_id": "100", "mailbox": self.mailbox}

    monkeypatch.setattr(readers, "fetch_source", slow)
    monkeypatch.setattr(inbox, "connect", lambda *_: Mailbox())
    discovery.start_daily_search(store)
    worker = Worker(store)
    worker.start()
    try:
        assert reading.wait(timeout=4)
        scheduler.save_schedules(store, scheduler.Schedules(inbox=True))
        until(lambda: inbox.inbox_status(store)["state"] == "ok")
        assert discovery.get_search_results(store)["status"] == "active"
    finally:
        release.set()
        worker.stop()
