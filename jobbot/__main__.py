import argparse
import json
import logging
import socket
import sqlite3
import sys
import webbrowser
from contextlib import closing
from http.client import HTTPConnection, HTTPException
from logging.handlers import RotatingFileHandler
from pathlib import Path

import uvicorn

from . import activation, gmail, inbox, migration, vault
from .api import app_for, launch_key
from .commands import dispatch, schemas
from .db import ROOT, Problem, Store, now, private_path, require, save_setting, setting
from .system import check_database
from .worker import Worker


def serve(store, port):
    require((ROOT / "dist" / "index.html").is_file(), "Build the dashboard with npm run build first.")
    logging.basicConfig(
        handlers=[RotatingFileHandler(store.root / "worker.log", maxBytes=1_000_000, backupCount=3)],
        format="%(asctime)s %(levelname)s %(message)s",
        level=logging.WARNING,
    )
    worker = Worker(store, port)
    server = uvicorn.Server(
        uvicorn.Config(
            app_for(store, port, worker),
            host="127.0.0.1",
            port=port,
            proxy_headers=False,
            server_header=False,
            access_log=False,
            log_level="warning",
        )
    )
    worker.on_exit = lambda: setattr(server, "should_exit", True)
    with socket.socket() as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind(("127.0.0.1", port))
            listener.listen()
        except OSError as exc:
            raise Problem("Dashboard port is already in use.") from exc
        server.run(sockets=[listener])
    require(server.started, "Could not start Job Bot. Check for another worker on this store.")


def ready(store, port):
    with store.tx(write=False) as db:
        worker = setting(db, "worker", {})
        if worker.get("port") != port or worker.get("at", 0) <= now() - 30:
            return False
    client = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        client.request("GET", "/health")
        response = client.getresponse()
        return response.status == 200 and json.loads(response.read(2048)) == {
            "service": "job-bot",
            "instance": worker["id"],
        }
    except (OSError, HTTPException, ValueError):
        return False
    finally:
        client.close()


def parser():
    cli = argparse.ArgumentParser(prog="jobbot")
    cli.add_argument("--home", type=Path, help="Private data directory outside the checkout")
    cli.add_argument("--port", type=int, default=8787)
    sub = cli.add_subparsers(dest="command", required=True)
    for name in [
        "init",
        "serve",
        "open",
        "stop",
        "health",
        "probe",
        "export-startup",
        "backup",
        "review-restore",
        "provider-key",
    ]:
        sub.add_parser(name)
    sub.add_parser("tools").add_argument("names", nargs="*", help="Limit output to these tools")
    for name in ["authorize", "disable"]:
        sub.add_parser(name).add_argument("permission", choices=tuple(activation.DESCRIPTIONS))
    restore = sub.add_parser("restore")
    restore.add_argument("snapshot", type=Path)
    restore.add_argument("destination", type=Path)
    transfer = sub.add_parser("migrate", help="Preview an offline Career Desk export")
    transfer.add_argument("source", type=Path)
    transfer.add_argument(
        "--apply", action="store_true", help="Back up and import into a stopped private store"
    )
    call = sub.add_parser("tool")
    call.add_argument("name")
    call.add_argument("--stdin", action="store_true", help="Read a JSON object from stdin")
    auth = sub.add_parser(
        "connect-gmail", help="Grant a single Gmail permission in Google's consent window."
    )
    auth.add_argument("scope", choices=("read", "send", "labels"))
    auth.add_argument(
        "client", type=Path, nargs="?", help="Desktop OAuth JSON, or reuse the connected Gmail client"
    )
    return cli


def run(args):
    require(1024 <= args.port <= 65535, "Choose a port between 1024 and 65535.")
    if args.command == "tools":
        return schemas(args.names)
    if args.command == "restore":
        return check_database(Store.restore(args.snapshot, args.destination))
    if args.command == "migrate":
        return migration.run_import(args.home, args.source, apply=args.apply)
    store = Store(args.home)
    match args.command:
        case "review-restore":
            return activation.review_restore(store)
        case "provider-key":
            return activation.save_provider_key(store)
        case "authorize":
            return activation.authorize(store, args.permission)
        case "disable":
            return activation.disable_permission(store, args.permission)
        case "connect-gmail":
            scope = {"read": gmail.READ_SCOPE, "send": gmail.SEND_SCOPE, "labels": gmail.LABEL_SCOPE}[
                args.scope
            ]
            if args.client:
                path = private_path(args.client)
                require(
                    path.is_file() and path.stat().st_size <= 65536,
                    "Choose a private desktop OAuth JSON file.",
                )
                client = json.loads(path.read_bytes())
            else:
                saved = vault.get(store.root, "gmail-read")
                require(saved, "Choose a private desktop OAuth JSON file or connect Gmail read first.")
                client = gmail.desktop_client(saved)
            return inbox.authorize(store, client, scope)
        case "init" | "health":
            return check_database(store)
        case "serve":
            serve(store, args.port)
        case "probe":
            return {"ready": ready(store, args.port)}
        case "export-startup":
            from . import startup

            return startup.export(store, args.port)
        case "stop":
            with store.tx() as db:
                worker = setting(db, "worker", {})
                if worker.get("id"):
                    require(worker.get("port") == args.port, "Check the selected worker port.")
                    save_setting(db, "shutdown", worker["id"])
            with closing(store.worker_lock(timeout=120)), store.tx() as db:
                if worker and setting(db, "worker", {}).get("id") == worker["id"]:
                    save_setting(db, "worker", {})
            return {"requested": bool(worker), "stopped": True}
        case "open":
            require(ready(store, args.port), "Start Job Bot for this data directory and port first.")
            url = f"http://127.0.0.1:{args.port}/#login={launch_key(store)}"
            require(webbrowser.open(url), "Could not open the default browser.")
        case "backup":
            return {"snapshot": str(store.backup())}
        case "tool":
            payload = json.load(sys.stdin) if args.stdin else {}
            return dispatch(store, args.name, payload)


def main():
    sys.stdin.reconfigure(encoding="utf-8-sig")
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        result = run(parser().parse_args())
        if result is not None:
            print(json.dumps(result, ensure_ascii=False, indent=2))
    except (Problem, OSError, ValueError, sqlite3.Error, gmail.GmailError, EOFError) as exc:
        reason = str(exc) if isinstance(exc, (Problem, gmail.GmailError)) else type(exc).__name__
        print(json.dumps({"error": reason}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
