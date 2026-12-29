import json
import re
from typing import Literal

from . import graph
from .commands import Input, tool
from .config import Text, fingerprint
from .db import dump, event, key, now, one, require, rows, setting
from .requirements import tool_key

PRIVATE = re.compile(
    r"\b(?:attest\w*|certif\w*|agree|accept|legal|signature|conflict|relocat\w*|compensation|salary|"
    r"terms|conditions|background check|disclos\w*|affirm|privacy|consent|authorization|authorized|"
    r"visa|sponsor\w*|citizen\w*|disabilit\w*|veteran|government|sex|gender|ethnic\w*|race|"
    r"travel|commute|office|hybrid|notice|commit\w*|referral|available|availability|"
    r"shifts?|weekends?|overtime|on[- ]call|work (?:nights?|evenings?)|can you work|willing to|"
    r"(?:for|with|to|at|by|of) (?:us|our)|previously (?:worked|applied)|former employee|"
    r"this (?:role|position|job|company)|essential (?:duties|functions)|our company|you agree|"
    r"you confirm|confirm that|current employer|employment status|i can|i will|i understand|i confirm|"
    r"i have read|i acknowledge|i am willing|our team|our mission|work here|this opportunity)\b",
    re.I,
)
VERIFICATION = re.compile(
    r"\b(?:otp|2fa|passcode|verification code|one[ -]time (?:password|code)|"
    r"security code|sms code|email code|authentication code|password|pin number|verification pin|"
    r"one time pin|confirmation code|one-time-code)\b",
    re.I,
)
PROFILE_FIELDS = {
    "name": "name",
    "full name": "name",
    "your full name": "name",
    "email": "email",
    "email address": "email",
    "e-mail address": "email",
    "contact email": "email",
    "phone": "phone",
    "phone number": "phone",
    "telephone": "phone",
    "contact phone": "phone",
    "location": "location",
    "current location": "location",
    "country": "country",
    "state": "state",
    "years of professional experience": "years_professional",
    "how many years of professional experience do you have": "years_professional",
    "years of coding experience": "years_coding",
    "how many years of coding experience do you have": "years_coding",
}
STANDING = {
    "are you legally authorized to work in the united states": "authorized",
    "are you authorized to work in the united states": "authorized",
    "do you require visa sponsorship": "needs_sponsorship",
}


class Field(Input):
    prompt: Text
    description: str = ""
    options: list[Text] = []
    kind: str = "text"
    input_type: str = ""
    scope: Literal["global", "employer", "job"] = "global"
    field: str = ""
    citation: str = ""


def normalize(text):
    return " ".join(text.casefold().split()).rstrip(" ?.*:")


def question_label(field):
    if normalize(field.prompt) in {"yes", "no", "i agree", "confirm", "accept"} and field.description:
        return field.description
    return field.prompt


def profile_answer(profile, field, scope):
    prompt = normalize(field.prompt)
    if field.description or field.kind == "checkbox" or field.scope != "global":
        return None
    if prompt in STANDING:
        if not profile.get("reuse_work_status"):
            return None
        answer = profile.get(STANDING[prompt])
        return None if answer is None else "Yes" if answer else "No"
    if scope != "global":
        return None
    if attr := PROFILE_FIELDS.get(prompt):
        value = profile.get(attr)
        if value is None or value == "":
            return None
        return str(value) if isinstance(value, str) else f"{value:g}"
    if match := re.fullmatch(
        r"(?:how many )?years of (?:(professional|production) )?experience (?:do you have )?(?:in|with|using) (.+)",
        prompt,
    ):
        name = f"{match[1]}_tool_years" if match[1] else "tool_years"
        years = {n for tool, n in profile.get(name, {}).items() if tool_key(tool) == tool_key(match[2])}
        if len(years) == 1:
            return f"{next(iter(years)):g}"
    return None


def identity(field: Field, job_id, employer):
    prompt = normalize(field.prompt)
    description = normalize(field.description)
    require(
        not VERIFICATION.search(prompt + " " + description),
        "Keep verification separate from saved answers.",
    )
    if prompt in {"yes", "no", "i agree", "confirm", "accept"} and description:
        prompt, description = description, ""
    require(prompt not in {"yes", "no"}, "Inspect the statement behind this control.")
    label = PROFILE_FIELDS.get(prompt, prompt)
    conditions = (label, description, field.kind, [normalize(v) for v in field.options])
    if (
        field.scope == "job"
        or field.kind == "checkbox"
        or PRIVATE.search(prompt + " " + description)
        or description
    ):
        scope = "job:" + job_id
    elif field.scope == "employer" or (employer and employer.casefold() in prompt):
        scope = "employer:" + employer
    else:
        scope = "global"
    return fingerprint(conditions), scope


def retire_imported_answers(db, profile):
    for fact in rows(
        db,
        "SELECT id,prompt FROM knowledge WHERE active=1 AND scope='global' AND origin='reviewed_import'",
    ):
        if profile_answer(profile, Field(prompt=fact["prompt"]), "global") is not None:
            db.execute("UPDATE knowledge SET active=0 WHERE id=?", (fact["id"],))
            event(db, "profile_replaced_imported_answer", fact["id"])


def retrieve(db, field, job_id, employer):
    topic, scope = identity(field, job_id, employer)
    fact = one(
        db,
        "SELECT id,answer FROM knowledge WHERE active=1 AND topic=? AND scope IN (?,?) ORDER BY (scope=?) DESC LIMIT 1",
        (topic, scope, "job:" + job_id, "job:" + job_id),
    )
    if fact and (not field.options or fact["answer"] in field.options):
        return fact["answer"], "answer:" + fact["id"]
    profile = setting(db, "profile", {})
    value = profile_answer(profile, field, scope)
    if value and (not field.options or value in field.options):
        return value, "profile:" + topic + ":" + fingerprint([profile, value])
    return None, None


def resolve(db, field, job_id, employer, *, generated=None):
    topic, scope = identity(field, job_id, employer)
    value, source = retrieve(db, field, job_id, employer)
    if not source and generated:
        value, source = generated
    field_id = field.field or topic
    if source:
        db.execute(
            """UPDATE questions SET answer_id=?,profile_evidence=? WHERE job_id=? AND topic=? AND scope=?
               AND answer_id IS NULL""",
            (
                source[7:] if source.startswith("answer:") else None,
                source if source.startswith("profile:") else None,
                job_id,
                topic,
                scope,
            ),
        )
        db.execute(
            """INSERT INTO responses VALUES(?,?,?,?,?,?) ON CONFLICT(job_id,field) DO UPDATE SET
                   prompt=excluded.prompt,answer=excluded.answer,evidence=excluded.evidence,at=excluded.at""",
            (job_id, field_id, question_label(field), value, source, now()),
        )
        return {
            "field": field_id,
            "answer": value,
            "evidence": source,
            "citation_corrected": bool(field.citation and field.citation != source),
        }
    db.execute(
        """INSERT INTO questions(id,job_id,topic,scope,prompt,details,created)
               VALUES(?,?,?,?,?,?,?) ON CONFLICT(job_id,topic,scope) DO UPDATE SET
               answer_id=NULL,profile_evidence=NULL,details=excluded.details""",
        (
            key(),
            job_id,
            topic,
            scope,
            question_label(field),
            dump(field.model_dump(exclude={"citation"})),
            now(),
        ),
    )
    return {"field": field_id, "needs_answer": True}


def evidence_current(db, job_id, source, value):
    if source.startswith("guided:"):
        from .form_decisions import evidence_current as generated_current

        return generated_current(db, job_id, source, value)
    override = "job:" + job_id
    if source.startswith("answer:"):
        return bool(
            one(
                db,
                """SELECT 1 FROM knowledge k WHERE k.active=1 AND k.id=? AND k.answer=?
                    AND NOT EXISTS (SELECT 1 FROM knowledge other
                    WHERE other.topic=k.topic AND other.active=1 AND other.scope=? AND other.id<>k.id)""",
                (source[7:], value, override),
            )
        )
    if source.startswith("profile:"):
        _, topic, stamp = source.split(":")
        return stamp == fingerprint([setting(db, "profile", {}), value]) and not one(
            db,
            "SELECT 1 FROM knowledge WHERE active=1 AND topic=? AND scope IN ('global',?)",
            (topic, override),
        )
    return False


def revise(db, topic, scope, prompt, value, origin):
    previous = one(
        db,
        "SELECT * FROM knowledge WHERE topic=? AND scope=? ORDER BY revision DESC LIMIT 1",
        (topic, scope),
    )
    if previous and previous["active"] and previous["answer"] == value:
        return previous["id"]
    if previous:
        db.execute("UPDATE knowledge SET active=0 WHERE id=?", (previous["id"],))
        db.execute(
            "UPDATE questions SET suggestion=NULL,evidence=NULL WHERE answer_id IS NULL AND suggestion IS NOT NULL"
        )
    fact_id = key()
    db.execute(
        """INSERT INTO knowledge(id,topic,scope,revision,prompt,answer,origin,created)
               VALUES(?,?,?,?,?,?,?,?)""",
        (
            fact_id,
            topic,
            scope,
            previous["revision"] + 1 if previous else 1,
            prompt,
            value,
            origin,
            now(),
        ),
    )
    event(db, "answer_saved", fact_id, previous=previous["id"] if previous else None)
    return fact_id


def unanswered(db, job_id):
    return one(db, "SELECT 1 FROM pending_questions WHERE job_id=?", (job_id,))


def recheck_profile(db):
    pending = rows(
        db,
        """SELECT q.id,q.job_id,q.details,q.profile_evidence,j.employer
           FROM questions q JOIN applications a ON q.job_id=a.job_id JOIN jobs j ON j.id=a.job_id
           WHERE q.answer_id IS NULL AND a.stopped=0 AND a.applied_at IS NULL""",
    )
    affected = set()
    for q in pending:
        job_id = q["job_id"]
        field = Field.model_validate_json(q["details"])
        _, source = retrieve(db, field, job_id, q["employer"])
        current = source if source and source.startswith("profile:") else None
        if current == q["profile_evidence"]:
            continue
        db.execute("UPDATE questions SET profile_evidence=? WHERE id=?", (current, q["id"]))
        if current and q["profile_evidence"]:
            continue
        affected.add(job_id)
        event(
            db,
            "question_supported_by_profile" if current else "profile_support_removed",
            job_id,
            question_id=q["id"],
        )
    for job_id in sorted(affected):
        if not unanswered(db, job_id):
            _resume(db, job_id)
            continue
        node = one(
            db,
            """SELECT n.id FROM applications a JOIN nodes n ON n.id=a.node_id
               WHERE a.job_id=? AND a.stage IN ('ready','recovery') AND n.state IN ('ready','waiting_dot')""",
            (job_id,),
        )
        if node:
            graph.transition(db, node["id"], "waiting_person")
            db.execute(
                "UPDATE applications SET stage='needs_answer',updated=? WHERE job_id=?", (now(), job_id)
            )


@tool(owner=True)
def needs_answer(store):
    with store.tx(write=False) as db:
        unresolved = rows(
            db,
            """SELECT q.*,j.title,c.name AS company FROM pending_questions q JOIN jobs j ON j.id=q.job_id
                    JOIN companies c ON c.id=j.employer JOIN applications a ON a.job_id=q.job_id
                    WHERE a.stage='needs_answer' AND a.stopped=0 ORDER BY q.created,q.position""",
        )
        groups = {}
        for q in unresolved:
            group = groups.setdefault(
                (q["topic"], q["scope"]),
                {
                    "id": q["id"],
                    "field": json.loads(q["details"]),
                    "scope": q["scope"].split(":")[0],
                    "suggestion": q["suggestion"],
                    "evidence": json.loads(q["evidence"] or "[]"),
                    "jobs": [],
                },
            )
            group["jobs"].append(
                {
                    **{k: q[k] for k in ("id", "job_id", "title", "company", "suggestion")},
                    "evidence": json.loads(q["evidence"] or "[]"),
                }
            )
        return list(groups.values())


@tool(owner=True)
def saved_answers(store, search: str = "", history: bool = False):
    with store.tx(write=False) as db:
        return rows(
            db,
            """SELECT * FROM knowledge WHERE (active=1 OR ?) AND
                   (instr(lower(prompt),lower(?)) OR instr(lower(answer),lower(?)))
                   ORDER BY created DESC,rowid DESC LIMIT 250""",
            (history, search, search),
        )


def _resume(db, job_id):
    a = one(
        db,
        """SELECT a.*,n.state,r.control FROM applications a JOIN nodes n ON n.id=a.node_id
             JOIN runs r ON r.id=n.run_id WHERE a.job_id=?""",
        (job_id,),
    )
    if not a or a["stopped"] or a["hold"] or a["stage"] != "needs_answer" or a["control"] == "cancelled":
        return
    if unanswered(db, job_id):
        return
    if a["state"] == "waiting_person":
        graph.resume(db, a["node_id"], "waiting_person")
        db.execute("UPDATE applications SET stage='ready',updated=? WHERE job_id=?", (now(), job_id))
        event(db, "questions_resolved", job_id)


@tool(owner=True)
def answer_question(
    store, question_id: str, answer: Text, reuse: bool = False, question_ids: list[str] | None = None
):
    with store.tx() as db:
        first = one(db, "SELECT * FROM pending_questions WHERE id=?", (question_id,))
        require(first, "Question already resolved or changed.")
        ids = set(question_ids or [question_id])
        require(
            question_id in ids and (reuse or len(ids) == 1),
            "Choose scoped reuse before sharing this answer.",
        )
        peers = rows(
            db,
            """SELECT q.* FROM pending_questions q JOIN applications a ON a.job_id=q.job_id
                   WHERE q.topic=? AND q.scope=? AND a.stage='needs_answer' AND a.stopped=0""",
            (first["topic"], first["scope"]),
        )
        chosen = [r for r in peers if r["id"] in ids]
        require(len(chosen) == len(ids), "The selected questions changed or have different scopes.")
        scope = first["scope"] if reuse else "job:" + first["job_id"]
        for q in chosen:
            field = Field.model_validate_json(q["details"])
            require(not field.options or answer in field.options, "Select an available answer.")
        fact = revise(db, first["topic"], scope, first["prompt"], answer, "human")
        for q in chosen:
            db.execute("UPDATE questions SET answer_id=? WHERE id=?", (fact, q["id"]))
            event(db, "question_answered", q["job_id"], answer_id=fact, question_id=q["id"])
            _resume(db, q["job_id"])
        return {"resolved": len(chosen), "answer_id": fact}


@tool(owner=True)
def correct_answer(store, answer_id: str, value: Text):
    with store.tx() as db:
        previous = one(db, "SELECT * FROM knowledge WHERE id=? AND active=1", (answer_id,))
        require(previous, "This answer has already changed.")
        for question in db.execute("SELECT details FROM questions WHERE answer_id=?", (answer_id,)):
            options = Field.model_validate_json(question[0]).options
            require(not options or value in options, "Select an available answer.")
        replacement = revise(
            db, previous["topic"], previous["scope"], previous["prompt"], value, "correction"
        )
        db.execute("UPDATE questions SET answer_id=? WHERE answer_id=?", (replacement, answer_id))
        return {"answer_id": replacement}


@tool(owner=True)
def add_fact(store, prompt: Text, answer: Text):
    field = Field(prompt=prompt)
    topic, scope = identity(field, "", "")
    require(scope == "global", "Use the exact application's question for this commitment.")
    with store.tx() as db:
        fact = revise(db, topic, scope, prompt, answer, "human")
        return {"answer_id": fact}
