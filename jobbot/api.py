import hashlib
import json
import logging
import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .commands import dispatch
from .db import ROOT, Problem, Store, now, one, require
from .worker import Worker

MAX_BODY = 16 * 1024 * 1024


def digest(token: str):
    return hashlib.sha256(token.encode()).hexdigest()


def launch_key(store):
    token = secrets.token_urlsafe(32)
    with store.tx() as db:
        db.execute("DELETE FROM logins WHERE expires<=?", (now(),))
        db.execute("INSERT INTO logins VALUES(?,'launch',?)", (digest(token), now() + 90))
    return token


def authorized(db, token):
    return (
        one(
            db,
            "SELECT 1 FROM logins WHERE purpose='session' AND digest=? AND expires>?",
            (digest(token), now()),
        )
        is not None
    )


def app_for(store: Store, port: int, worker: Worker | None = None):
    origin = f"http://127.0.0.1:{port}"

    @asynccontextmanager
    async def lifetime(app):
        if worker:
            worker.start()
        try:
            yield
        finally:
            if worker:
                worker.stop()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifetime)

    @app.middleware("http")
    async def security(request: Request, call_next):
        if request.headers.get("host") != f"127.0.0.1:{port}":
            return JSONResponse({"error": "Invalid host."}, 400)
        if request.method != "GET" and (
            request.headers.get("origin") != origin
            or request.headers.get("content-type", "").split(";")[0] != "application/json"
            or request.headers.get("x-job-bot") != "dashboard"
        ):
            return JSONResponse({"error": "Local dashboard required."}, 403)
        try:
            response = await call_next(request)
        except Exception as exc:
            logging.error("Dashboard request failed (%s)", type(exc).__name__)
            return JSONResponse({"error": "Request failed. Check worker health."}, 500)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": (
                    "default-src 'self'; script-src 'self'; frame-ancestors 'none'; "
                    "object-src 'none'; base-uri 'none'; "
                    "form-action 'none'; img-src 'self' data:; style-src 'self' 'unsafe-inline'"
                ),
            }
        )
        return response

    @app.get("/health")
    def health():
        return {"service": "job-bot", "instance": worker.id if worker else None}

    @app.post("/api/{name}")
    async def api(name: str, request: Request):
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > MAX_BODY:
                return JSONResponse({"error": "Request too large."}, 413)
        try:
            data = json.loads(body)
            require(isinstance(data, dict), "A JSON object is required.")
            if name == "login":
                token = data.get("token")
                require(isinstance(token, str), "A launch link is required.")
                session = secrets.token_urlsafe(32)
                tab = secrets.token_urlsafe(32)
                with store.tx() as db:
                    used = db.execute(
                        "DELETE FROM logins WHERE purpose='launch' AND digest=? AND expires>?",
                        (digest(token), now()),
                    ).rowcount
                    require(used, "Launch link expired. Open the dashboard again.")
                    db.execute(
                        "INSERT INTO logins VALUES(?,'session',?)",
                        (digest(session + ":" + tab), now() + 43200),
                    )
                response = JSONResponse({"tab": tab})
                response.set_cookie(
                    "jb_" + digest(tab)[:16],
                    session,
                    path="/api/",
                    httponly=True,
                    samesite="strict",
                    max_age=43200,
                )
                return response
            tab = request.headers.get("x-job-bot-tab", "")
            cookie = "jb_" + digest(tab)[:16]
            token = request.cookies.get(cookie, "") + ":" + tab
            with store.tx(write=False) as db:
                if not authorized(db, token):
                    return JSONResponse({"error": "Open a fresh dashboard link."}, 401)
            if name == "logout":
                with store.tx() as db:
                    db.execute("DELETE FROM logins WHERE digest=?", (digest(token),))
                response = JSONResponse({"ok": True})
                response.delete_cookie(cookie, path="/api/")
                return response
            return await run_in_threadpool(dispatch, store, name, data, owner=True)
        except Problem as exc:
            return JSONResponse({"error": str(exc)}, 409)
        except ValueError:
            return JSONResponse({"error": "Invalid request."}, 400)

    @app.get("/")
    def index():
        return FileResponse(ROOT / "dist" / "index.html")

    app.mount("/assets", StaticFiles(directory=ROOT / "dist" / "assets", check_dir=False))
    return app
