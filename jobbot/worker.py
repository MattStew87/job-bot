import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import (
    applications,
    browser,
    delivery,
    discovery,
    graph,
    inbox,
    jobs,
    network,
    scheduler,
    shortlist,
)
from .config import authorized, preferences
from .db import Problem, Store, event, key, now, rows, save_setting, setting


def next_browser(store, owner):
    with store.tx() as db:
        if setting(db, "paused") or setting(db, "restored") or not authorized(db):
            return None
        prefs = preferences(db)
        for app in rows(
            db,
            """SELECT a.* FROM applications a JOIN nodes n ON a.node_id=n.id
                  JOIN runs r ON n.run_id=r.id WHERE a.strategy='dot' AND a.stage='ready'
                  AND a.failures=0 AND n.state='waiting_dot' AND n.due<=?
                  AND r.control='active' AND r.used<r.budget""",
            (now(),),
        ):
            jobs.sync_route(db, app, jobs.job_data(db, app["job_id"]), prefs)
        for node in rows(
            db,
            """SELECT n.subject,n.id FROM nodes n JOIN runs r ON r.id=n.run_id
                  WHERE n.step='apply' AND n.route='local' AND n.state='ready' AND n.due<=?
                  AND r.control='active' AND r.used<r.budget ORDER BY n.due,n.rowid LIMIT 10""",
            (now(),),
        ):
            try:
                return applications.take(db, node["subject"], owner, "local")
            except Problem as exc:
                db.execute(
                    "UPDATE nodes SET reason=?,due=? WHERE id=? AND state='ready'",
                    (str(exc), now() + 300, node["id"]),
                )
        return None


class Worker:
    def __init__(self, store: Store, port: int | None = None):
        self.store = store
        self.port = port
        self.slot = None
        self.id = key()
        self.halt = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True, name="jobbot-worker")
        self.on_exit = None
        self.next_housekeeping = 0
        self.shortlist_cursor = 0
        self.review_cursor = 0
        self.pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="local-work")
        self.running = set()
        self.mail_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mail-sync")
        self.mail_task = None
        self.sender = ThreadPoolExecutor(max_workers=1, thread_name_prefix="approved-mail")
        self.sending = None

    def heartbeat(self, *, starting=False):
        with self.store.tx() as db:
            if setting(db, "shutdown") == self.id:
                return False
            if starting:
                db.execute("DELETE FROM logins")
                event(db, "worker_started")
            elif setting(db, "worker", {}).get("id") != self.id:
                return False
            save_setting(db, "worker", {"at": now(), "id": self.id, "port": self.port})
        return True

    def tick(self):
        for future in self.running.copy():
            if future.done():
                self.running.remove(future)
                if error := future.exception():
                    logging.warning("Local work interrupted (%s)", type(error).__name__)
        if time.monotonic() >= self.next_housekeeping:
            self.next_housekeeping = time.monotonic() + 15
            applications.clean_uploads(self.store)
            scheduler.due(self.store)
            with self.store.tx() as db:
                graph.expire(db)
                network.retire_searches(db)
                self.review_cursor = discovery.refresh_reviews(db, self.review_cursor)
                self.shortlist_cursor = shortlist.queue_automatic(db, self.shortlist_cursor)
        with self.store.tx(write=False) as db:
            if setting(db, "paused") or setting(db, "restored"):
                return
            slots = preferences(db)["workers"]
        if self.mail_task and self.mail_task.done():
            if error := self.mail_task.exception():
                logging.warning("Inbox check interrupted (%s)", type(error).__name__)
            self.mail_task = None
        if not self.mail_task and inbox.due(self.store):
            self.mail_task = self.mail_pool.submit(inbox.sync_once, self.store, scheduled=True)
        if (not self.sending or self.sending.done()) and (draft := delivery.pending_email(self.store)):
            self.sending = self.sender.submit(delivery.process_email, self.store, draft)
        while len(self.running) < slots and not self.halt.is_set():
            lease = discovery.claim_search(self.store, self.id)
            if lease:
                task = discovery.process
            else:
                lease = next_browser(self.store, self.id)
                if not lease:
                    break
                task = browser.launch
            self.running.add(self.pool.submit(task, self.store, lease))

    def run(self):
        while not self.halt.is_set():
            try:
                if not self.heartbeat():
                    self.halt.set()
                    if self.on_exit:
                        self.on_exit()
                    break
                self.tick()
            except Exception as exc:
                logging.error("Worker tick failed (%s)", type(exc).__name__)
            self.halt.wait(0.5 if self.running else 2)

    def start(self):
        slot = self.store.worker_lock()
        try:
            self.heartbeat(starting=True)
            self.thread.start()
            self.slot = slot
        except BaseException:
            slot.close()
            raise

    def stop(self):
        if self.slot is None:
            return
        try:
            self._shutdown()
        finally:
            self.slot.close()
            self.slot = None

    def _shutdown(self):
        self.halt.set()
        with self.store.tx() as db:
            if setting(db, "worker", {}).get("id") == self.id:
                save_setting(db, "shutdown", self.id)
        if self.thread.is_alive():
            self.thread.join(timeout=10)
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.mail_pool.shutdown(wait=True, cancel_futures=True)
        self.sender.shutdown(wait=True, cancel_futures=True)
        with self.store.tx() as db:
            if setting(db, "worker", {}).get("id") == self.id:
                save_setting(db, "worker", {})
                event(db, "worker_stopped")
