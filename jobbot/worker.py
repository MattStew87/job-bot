import logging
import threading

from .db import Store, event, key, now, save_setting, setting


class Worker:
    def __init__(self, store: Store):
        self.store = store
        self.id = key()
        self.halt = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True, name="jobbot-worker")
        self.on_exit = None

    def heartbeat(self):
        with self.store.tx() as db:
            if setting(db, "shutdown") == self.id:
                return False
            save_setting(db, "worker", {"at": now(), "id": self.id})
        return True

    def run(self):
        while not self.halt.is_set():
            try:
                if not self.heartbeat():
                    self.halt.set()
                    if self.on_exit:
                        self.on_exit()
                    break
            except Exception as exc:
                logging.error("Worker tick failed (%s)", type(exc).__name__)
            self.halt.wait(2)

    def start(self):
        self.thread.start()

    def stop(self):
        self.halt.set()
        self.thread.join(timeout=10)
        with self.store.tx() as db:
            if setting(db, "worker", {}).get("id") == self.id:
                save_setting(db, "worker", {})
                event(db, "worker_stopped")
