import json
import os
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = Path(__file__).with_name("schema")


class Problem(ValueError):
    """A safe reason to decline an operation."""


def require(condition, explanation):
    if not condition:
        raise Problem(explanation)


def now() -> int:
    return int(time.time())


def key() -> str:
    return uuid.uuid4().hex


def dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def one(db, query, args=()):
    return db.execute(query, args).fetchone()


def rows(db, query, args=()):
    return [dict(r) for r in db.execute(query, args)]


def setting(db, name, default=None):
    row = one(db, "SELECT value FROM settings WHERE name=?", (name,))
    return json.loads(row[0]) if row else default


def save_setting(db, name, value):
    db.execute(
        "INSERT INTO settings(name,value) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",
        (name, dump(value)),
    )


def event(db, kind, subject="", **details):
    db.execute(
        "INSERT INTO events(at,kind,subject,details) VALUES(?,?,?,?)",
        (now(), kind, subject, dump(details)),
    )


def private_path(path: Path) -> Path:
    path = path.expanduser().resolve()
    require(
        not path.is_relative_to(ROOT) and not any((p / ".git").exists() for p in (path, *path.parents)),
        "Choose a private path outside all Git checkouts.",
    )
    return path


def home() -> Path:
    if directory := os.environ.get("JOB_BOT_HOME"):
        return private_path(Path(directory))
    base = Path(os.environ["LOCALAPPDATA"]) if os.name == "nt" else Path.home() / ".local" / "share"
    return private_path(base / "JobBot")


def verify(db):
    require(one(db, "PRAGMA integrity_check")[0] == "ok", "Database integrity check failed.")
    require(one(db, "PRAGMA foreign_key_check") is None, "Invalid references in database.")


class Store:
    def __init__(self, root: Path | None = None):
        self.root = private_path(root) if root is not None else home()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = private_path(self.root / "jobbot.sqlite3")
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            self._migrate(db)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        return db

    def worker_lock(self, timeout=0):
        """Keep this separate connection open until all work has stopped."""
        slot = sqlite3.connect(private_path(self.root / "worker.lock"), timeout=timeout)
        try:
            slot.execute("BEGIN EXCLUSIVE")
        except sqlite3.Error as exc:
            slot.close()
            if exc.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                raise Problem("A worker is already running for this private store.") from exc
            raise
        return slot

    @staticmethod
    def _migrate(db):
        scripts = sorted(MIGRATIONS.glob("*.sql"))
        version = one(db, "PRAGMA user_version")[0]
        require(version <= len(scripts), "This database needs a newer Job Bot.")
        if version == len(scripts):
            return
        db.execute("BEGIN IMMEDIATE")
        version = one(db, "PRAGMA user_version")[0]
        for number, path in enumerate(scripts, 1):
            require(path.name.startswith(f"{number:03}_"), "Missing database migration.")
            if number <= version:
                continue
            statement = ""
            for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
                statement += line
                if sqlite3.complete_statement(statement):
                    db.execute(statement)
                    statement = ""
            require(not statement.strip(), "Incomplete database migration.")
            db.execute(f"PRAGMA user_version={number}")
        if 0 < version < 13 <= len(scripts):
            from .knowledge import recheck_profile

            recheck_profile(db)
        verify(db)
        db.commit()

    @contextmanager
    def tx(self, *, write=True):
        with closing(self.connect()) as db:
            if not write:
                db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def backup(self) -> Path:
        folder = private_path(self.root / "backups")
        folder.mkdir(exist_ok=True, mode=0o700)
        target = folder / f"jobbot-{now()}-{key()[:8]}.sqlite3"
        temp = target.with_suffix(".tmp")
        with closing(self.connect()) as src, closing(sqlite3.connect(temp)) as dest:
            src.backup(dest)
            verify(dest)
            dest.execute("PRAGMA journal_mode=DELETE")
        temp.replace(target)
        return target

    @classmethod
    def restore(cls, snapshot: Path, destination: Path):
        from .activation import quarantine

        snapshot = private_path(snapshot)
        destination = private_path(destination)
        require(snapshot.is_file(), "Select a Job Bot backup.")
        require(
            not destination.exists(), "Restore into a new private directory. Existing data is preserved."
        )
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with TemporaryDirectory(dir=destination.parent, prefix=".jobbot-restore-") as folder:
            pending = Path(folder) / "pending"
            pending.mkdir(mode=0o700)
            with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)) as src:
                src.execute("PRAGMA trusted_schema=OFF")
                verify(src)
                require(one(src, "PRAGMA application_id")[0] == 0x4A4F4242, "Unknown backup format.")
                with closing(sqlite3.connect(pending / "jobbot.sqlite3")) as dest:
                    src.backup(dest)
            with cls(pending).tx() as db:
                save_setting(db, "paused", True)
                save_setting(db, "restored", True)
                save_setting(db, "permissions", {})
                save_setting(db, "schedules", {})
                quarantine(db)
                db.execute("DELETE FROM logins")
                event(db, "backup_restored")
                verify(db)
            require(not destination.exists(), "Choose a new directory before restoring.")
            pending.rename(destination)
        return cls(destination)
