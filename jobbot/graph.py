"""Durable work. Call mutators in the same transaction as the domain change."""

import json
from typing import Literal

from .commands import tool
from .config import authorized
from .db import Problem, dump, event, key, now, one, require, rows, setting

READY = {"local": "ready", "dot": "waiting_dot", "model": "waiting_model"}
TERMINAL = {"done", "failed", "cancelled"}
WAIT = {"waiting_person", "waiting_service", "waiting_receipt", "blocked"}


def start(db, kind: str, trigger: str, params: dict, *, budget: int = 250):
    existing = one(db, "SELECT id FROM runs WHERE kind=? AND trigger_key=?", (kind, trigger))
    if existing:
        return existing["id"], False
    require(0 < budget <= 100000, "Invalid run budget.")
    run = key()
    db.execute(
        "INSERT INTO runs(id,kind,trigger_key,budget,params,created) VALUES(?,?,?,?,?,?)",
        (run, kind, trigger, budget, dump(params), now()),
    )
    event(db, kind + "_started", run)
    return run, True


def _history(db, node_id):
    db.execute(
        """INSERT INTO transitions(node_id,at,state,reason,checkpoint)
                  SELECT id,updated,state,reason,checkpoint FROM nodes WHERE id=?""",
        (node_id,),
    )


def add(
    db,
    run: str,
    step: str,
    subject: str,
    *,
    route="local",
    resource=None,
    payload=None,
    needs=(),
    max_failures=3,
    wait=None,
):
    existing = one(
        db, "SELECT id FROM nodes WHERE run_id=? AND step=? AND subject=?", (run, step, subject)
    )
    if existing:
        return existing["id"]
    require(
        one(db, "SELECT 1 FROM runs WHERE id=? AND control IN ('active','paused')", (run,)),
        "Workflow has ended.",
    )
    require(wait is None or wait in WAIT, "Invalid wait.")
    node_id = key()
    db.execute(
        """INSERT INTO nodes(id,run_id,step,subject,route,state,resource,due,max_failures,payload,updated)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (
            node_id,
            run,
            step,
            subject,
            route,
            wait or READY[route],
            resource,
            now(),
            max_failures,
            dump(payload or {}),
            now(),
        ),
    )
    for parent in set(needs):
        require(
            one(db, "SELECT 1 FROM nodes WHERE id=? AND run_id=?", (parent, run)),
            "Dependencies must precede this step in the same run.",
        )
        db.execute("INSERT INTO edges VALUES(?,?)", (node_id, parent))
    _history(db, node_id)
    return node_id


def transition(db, node_id, state, *, reason="", checkpoint=None, due=None):
    db.execute(
        """UPDATE nodes SET state=?,reason=?,checkpoint=coalesce(?,checkpoint),due=?,
                  token=NULL,owner=NULL,expires=NULL,updated=? WHERE id=?""",
        (
            state,
            reason,
            dump(checkpoint) if checkpoint is not None else None,
            now() if due is None else due,
            now(),
            node_id,
        ),
    )
    _history(db, node_id)
    if state in TERMINAL:
        run = one(db, "SELECT run_id FROM nodes WHERE id=?", (node_id,))[0]
        settle(db, run)


def settle(db, run):
    ended = db.execute(
        """UPDATE runs SET control='complete',finished=? WHERE id=? AND control='active'
                  AND NOT EXISTS (SELECT 1 FROM nodes WHERE run_id=? AND state NOT IN ('done','failed','cancelled'))""",
        (now(), run, run),
    ).rowcount
    if ended:
        event(db, "workflow_finished", run)


def active(db):
    require(not setting(db, "paused", False) and not setting(db, "restored", False), "Worker paused.")
    stopping = setting(db, "shutdown")
    require(not stopping or setting(db, "worker", {}).get("id") != stopping, "Worker stopping.")


def _failure(db, node, reason):
    count = node["failures"] + 1
    db.execute("UPDATE nodes SET failures=? WHERE id=?", (count, node["id"]))
    if count >= node["max_failures"]:
        transition(db, node["id"], "failed", reason=reason)
    else:
        transition(
            db, node["id"], "retry", reason=reason, due=now() + min(300, 5 * 2 ** min(count - 1, 6))
        )


def expire(db):
    for node in rows(db, "SELECT * FROM nodes WHERE state='running' AND expires<=?", (now(),)):
        if (node["resource"] or "").startswith("browser:"):
            transition(
                db,
                node["id"],
                "blocked",
                reason="Confirm the previous browser has stopped before claiming again.",
            )
        else:
            _failure(db, node, "Worker lease expired")
    for node in rows(
        db,
        """SELECT n.id FROM runs r JOIN nodes n ON n.run_id=r.id
           WHERE r.used>=r.budget AND r.control='active'
           AND n.state IN ('ready','retry','waiting_dot','waiting_model')""",
    ):
        transition(db, node["id"], "failed", reason="Run budget reached")


_IN_SCOPE = """
    (r.kind<>'supplement' OR json_extract(r.params,'$.search') IS NULL OR EXISTS (
        SELECT 1 FROM runs daily WHERE daily.id=json_extract(r.params,'$.search')
          AND daily.kind='daily' AND daily.control IN ('active','complete')))
    AND (n.step<>'research' OR NOT EXISTS (
        SELECT 1 FROM networking_searches s WHERE s.id=n.subject AND s.deadline<=?))
    """
_AVAILABLE = f"""
    FROM nodes n JOIN runs r ON r.id=n.run_id
    WHERE r.control='active' AND r.version=1 AND r.used<r.budget AND {_IN_SCOPE}
      AND n.route=? AND n.state IN (?, 'retry')
      AND n.due<=? AND NOT EXISTS (
          SELECT 1 FROM edges e JOIN nodes parent ON parent.id=e.needs
          WHERE e.node_id=n.id AND parent.state NOT IN ('done','failed','cancelled'))
      AND NOT EXISTS (SELECT 1 FROM nodes busy WHERE busy.resource=n.resource AND (busy.state='running' OR (busy.state='blocked' AND busy.resource LIKE 'browser:%')))
    """


def claim(db, owner, *, route="local", node_id=None, ttl=120, steps=None):
    require(0 < len(owner.strip()) <= 80 and 5 <= ttl <= 1800, "Invalid worker or lease duration.")
    active(db)
    expire(db)
    node = one(
        db,
        "SELECT n.* "
        + _AVAILABLE
        + """
            AND (? IS NULL OR n.id=?)
            AND (? IS NULL OR n.step IN (SELECT value FROM json_each(?))) ORDER BY n.due,n.rowid LIMIT 1""",
        (now(), route, READY[route], now(), node_id, node_id, None if steps is None else 1, dump(steps)),
    )
    if not node:
        return None
    token = key()
    db.execute(
        """UPDATE nodes SET state='running',token=?,owner=?,expires=?,updated=? WHERE id=?""",
        (token, owner, now() + ttl, now(), node["id"]),
    )
    db.execute("UPDATE runs SET used=used+1 WHERE id=?", (node["run_id"],))
    _history(db, node["id"])
    return {
        "id": node["id"],
        "run_id": node["run_id"],
        "step": node["step"],
        "subject": node["subject"],
        "token": token,
        "expires": now() + ttl,
        "checkpoint": json.loads(node["checkpoint"]),
        "payload": json.loads(node["payload"]),
    }


def owned(db, node_id, token, *, check_active=True):
    if check_active:
        active(db)
    node = one(
        db,
        f"""SELECT n.*,r.control FROM nodes n JOIN runs r ON r.id=n.run_id
                    WHERE n.id=? AND n.state='running' AND n.token=? AND n.expires>?
                    AND (? OR ({_IN_SCOPE}))""",
        (node_id, token, now(), not check_active, now()),
    )
    require(
        node and (not check_active or node["control"] == "active"),
        "Work was paused, reassigned or expired.",
    )
    return node


def advance(db, node_id, token, *, state="done", checkpoint=None, reason=""):
    node = owned(db, node_id, token)
    if state == "retry":
        _failure(db, node, reason)
        return
    require(state in WAIT | TERMINAL | set(READY.values()), "Invalid transition.")
    transition(db, node_id, state, checkpoint=checkpoint, reason=reason)


def resume(db, node_id, expected):
    node = one(db, "SELECT route,state FROM nodes WHERE id=?", (node_id,))
    require(node and node["state"] == expected and expected in WAIT, "Work has changed.")
    transition(db, node_id, READY[node["route"]])


def _cancel_steps(db, run_id):
    db.execute("UPDATE runs SET control='cancelled',finished=? WHERE id=?", (now(), run_id))
    for node in rows(
        db,
        "SELECT id FROM nodes WHERE run_id=? AND state NOT IN ('done','failed','cancelled')",
        (run_id,),
    ):
        transition(db, node["id"], "cancelled", reason="Cancelled by owner")
    event(db, "run_cancelled", run_id)


@tool(owner=True)
def control_run(store, run_id: str, action: Literal["pause", "resume", "cancel"]):
    with store.tx() as db:
        run = one(db, "SELECT * FROM runs WHERE id=?", (run_id,))
        require(run and run["control"] in {"active", "paused"}, "Run has already ended.")
        state = {"pause": "paused", "resume": "active", "cancel": "cancelled"}[action]
        if action == "cancel":
            if run["kind"] == "daily":
                for child in rows(
                    db,
                    """SELECT id FROM runs WHERE kind='supplement'
                    AND control IN ('active','paused') AND json_extract(params,'$.search')=?""",
                    (run_id,),
                ):
                    _cancel_steps(db, child["id"])
            db.execute(
                """UPDATE applications SET stopped=1,stage=CASE WHEN job_id IN
                    (SELECT job_id FROM attempts WHERE state IN ('reserved','uncertain'))
                    THEN 'awaiting_confirmation' ELSE 'skipped' END,updated=?
                WHERE node_id IN (SELECT id FROM nodes WHERE run_id=? AND step='apply')
                AND applied_at IS NULL AND stage IN ('ready','needs_answer','verification','held','in_progress','recovery','awaiting_confirmation')""",
                (now(), run_id),
            )
            db.execute("DELETE FROM search_batches WHERE run_id=?", (run_id,))
            _cancel_steps(db, run_id)
        else:
            db.execute("UPDATE runs SET control=? WHERE id=?", (state, run_id))
            if action == "resume":
                settle(db, run_id)
            event(db, "run_" + state, run_id)
        return {"id": run_id, "control": state}


def dot_batch(db):
    from .applications import gate

    try:
        active(db)
    except Problem:
        return []
    work = []
    for node in db.execute(
        "SELECT n.id,n.step,n.subject,n.reason"
        + _AVAILABLE
        + " AND (n.step<>'apply' OR ?) ORDER BY n.due,n.rowid",
        (now(), "dot", "waiting_dot", now(), authorized(db)),
    ):
        if node["step"] == "apply":
            try:
                gate(db, node["subject"])
            except Problem:
                continue
        work.append(dict(node))
        if len(work) == 50:
            break
    return work


@tool()
def get_work(store):
    from .network import retire_searches

    with store.tx() as db:
        if setting(db, "paused") or setting(db, "restored"):
            return []
        retire_searches(db)
        expire(db)
    with store.tx(write=False) as db:
        return dot_batch(db)


@tool()
def claim_task(store, node_id: str, owner: str):
    from .network import retire_searches

    with store.tx() as db:
        row = one(db, "SELECT resource FROM nodes WHERE id=?", (node_id,))
        require(
            row and not (row["resource"] or "").startswith("browser:"),
            "Use claim_application for browser work.",
        )
        retire_searches(db)
        lease = claim(db, owner, route="dot", node_id=node_id, ttl=600)
    require(lease, "This task is no longer available.")
    return lease


@tool()
def heartbeat(store, node_id: str, token: str):
    with store.tx() as db:
        owned(db, node_id, token)
        expires = now() + 600
        db.execute("UPDATE nodes SET expires=? WHERE id=?", (expires, node_id))
        return {"expires": expires}


@tool()
def report_task(
    store, node_id: str, token: str, outcome: Literal["complete", "retry", "blocked"], note: str
):
    require(0 < len(note.strip()) <= 1500, "Provide a short evidence note.")
    with store.tx() as db:
        node = owned(db, node_id, token)
        require(
            node["route"] == "dot"
            and node["step"] in {"supplement", "investigate", "research", "review_mail"},
            "Use the dedicated workflow command.",
        )
        require(
            node["step"] != "research" or outcome != "complete",
            "Record each query with save_contact_research until the target or a limit is reached.",
        )
        advance(
            db,
            node_id,
            token,
            state="done" if outcome == "complete" else outcome,
            checkpoint={"note": note},
            reason="" if outcome == "complete" else note,
        )
        event(db, "task_reported", node["subject"], node_id=node_id, outcome=outcome)
        return {"id": node_id, "recorded": True}


@tool(owner=True)
def workflow_status(store):
    with store.tx(write=False) as db:
        return rows(
            db,
            """SELECT r.id,r.kind,r.control,r.created,r.finished,r.budget,r.used,
              count(n.id) AS total,sum(n.state='done') AS completed,sum(n.state='failed') AS failed,
              sum(n.state='blocked') AS blocked FROM runs r LEFT JOIN nodes n ON n.run_id=r.id
              GROUP BY r.id ORDER BY r.created DESC,r.rowid DESC LIMIT 60""",
        )
