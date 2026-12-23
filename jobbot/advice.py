"""The owner sees and selects the exact excerpts before an advisory request."""

import re
from typing import Literal

from . import graph, jobs, knowledge, models
from .commands import tool
from .config import approved_resume, fingerprint, read_pdf
from .db import dump, event, one, require, rows, setting

SENSITIVE = re.compile(
    r"@|https?://|(?:\d\D*){9}|(?:secret|password|passcode|token|one.time|verification code|api key)\b",
    re.I,
)
COMMON = {
    "with",
    "that",
    "have",
    "your",
    "about",
    "work",
    "from",
    "years",
    "please",
    "this",
    "experience",
    "using",
    "what",
    "which",
    "describe",
    "will",
}


def excerpts(db, job_id, prompt):
    terms = set(re.findall(r"[\w+#.]{3,}", prompt.lower().replace(".", " "))) - COMMON
    pool = []

    def add(name, text, *, always=False):
        clean = " ".join(text.split())
        if not clean or SENSITIVE.search(clean) or knowledge.VERIFICATION.search(clean):
            return
        clean = clean[:700]
        score = sum(term in clean.lower() for term in terms)
        if score or always:
            pool.append((score, {"id": name, "text": clean}))

    job = jobs.job_data(db, job_id)
    profile = setting(db, "profile", {})
    add("role", job["title"] + " at " + job["company"], always=True)
    add("posting", job.get("description", ""))
    if profile.get("skills"):
        add("skills", "Confirmed skills include " + ", ".join(profile["skills"]))
    for category in ("employment", "projects"):
        for number, entry in enumerate(profile.get(category, [])):
            add(
                f"{category}:{number}",
                category + " — " + ", ".join(f"{k} {v}" for k, v in entry.items()),
            )
    for fact in rows(
        db,
        "SELECT id,prompt,answer FROM knowledge WHERE scope='global' AND active=1 ORDER BY created DESC LIMIT 200",
    ):
        if knowledge.normalize(fact["prompt"]) not in knowledge.PROFILE_FIELDS:
            add("answer:" + fact["id"], fact["prompt"] + " " + fact["answer"])
    for evidence in rows(
        db,
        """SELECT digest,json_extract(record,'$.text') AS text FROM legacy_records
                    WHERE category='knowledge' AND state='accepted' ORDER BY rowid DESC LIMIT 200""",
    ):
        add("history:" + evidence["digest"], evidence["text"])
    resume = approved_resume(db)
    if resume:
        content = one(db, "SELECT content FROM documents WHERE id=?", (resume["id"],))[0]
        for index, line in enumerate(read_pdf(content).splitlines()):
            add("resume:" + resume["id"] + ":" + str(index), line)
    return [row for _, row in sorted(pool, key=lambda x: -x[0])[:8]]


def review(db, question_id):
    q = one(
        db,
        """SELECT q.* FROM questions q JOIN applications a ON a.job_id=q.job_id
        WHERE q.id=? AND q.answer_id IS NULL AND a.stage='needs_answer' AND a.stopped=0""",
        (question_id,),
    )
    require(q, "This question has changed.")
    field = knowledge.Field.model_validate_json(q["details"])
    prompt = field.prompt + " " + field.description
    draftable = bool(
        not field.options
        and field.kind in {"text", "textarea"}
        and not knowledge.PRIVATE.search(prompt)
        and not SENSITIVE.search(prompt)
        and not re.match(r"^(?:do|can|have|are|did|will|would|how many)\b", prompt, re.I)
        and len(prompt) <= 500
        and knowledge.normalize(prompt) not in knowledge.PROFILE_FIELDS
    )
    items = excerpts(db, q["job_id"], prompt) if draftable else []
    return {
        "question": prompt.strip(),
        "configured": "answer_draft" in setting(db, "model_settings", {}),
        "items": items,
        "draftable": draftable,
        "version": fingerprint([q["id"], prompt, items]),
    }


@tool(owner=True)
def question_evidence(store, question_id: str):
    with store.tx(write=False) as db:
        return review(db, question_id)


def selected(preview, version, ids):
    require(
        preview["draftable"] and preview["version"] == version, "Refresh the evidence before continuing."
    )
    items = [item for item in preview["items"] if item["id"] in ids]
    require(items and len(items) == len(ids), "Choose current evidence for this question.")
    return items


def draft(store, question_id, version, ids, *, provider=None):
    with store.tx(write=False) as db:
        graph.active(db)
        preview = review(db, question_id)
        items = selected(preview, version, ids)
    result = models.decide(store, "answer_draft", items, question=preview["question"], provider=provider)
    if not result:
        return {"suggestion": None, "evidence": []}
    with store.tx() as db:
        graph.active(db)
        selected(review(db, question_id), version, ids)
        cited = [item for item in items if item["id"] in result["citations"]]
        db.execute(
            "UPDATE questions SET suggestion=?,evidence=? WHERE id=?",
            (result["text"], dump(cited), question_id),
        )
        event(db, "answer_suggested", question_id)
        return {"suggestion": result["text"], "evidence": cited}


@tool(owner=True)
def suggest_answer(store, question_id: str, version: str, evidence_ids: list[str]):
    return draft(store, question_id, version, evidence_ids)


@tool(owner=True)
def answer_handoff(
    store, question_id: str, version: str, evidence_ids: list[str], route: Literal["dot", "codex"]
):
    preview = question_evidence(store, question_id)
    items = selected(preview, version, evidence_ids)
    return models.build_handoff(route, "answer_draft", items, question=preview["question"])


ReviewPurpose = Literal["qualification", "inbox"]


def qualification_evidence(db, job_id):
    job = jobs.normalize_job(jobs.job_data(db, job_id))
    app = jobs.application(db, job_id)
    grade = jobs.evaluate_job(db, job, job_id)
    require(
        app["stage"] == "review" and not app["stopped"] and grade["questions"],
        "Choose a posting with open qualification questions.",
    )
    questions = grade["questions"]
    items = [
        {"id": f"gap:{index}", "text": q[:700]}
        for index, q in enumerate(questions, 1)
        if not SENSITIVE.search(q) and not knowledge.VERIFICATION.search(q)
    ][:4]
    if items:
        items.extend(excerpts(db, job_id, " ".join(questions)))
    return (
        "What does the selected evidence establish about these requirements? Identify missing facts to verify.",
        items[:8],
        jobs.evidence_scope(db, job_id, job),
    )


def inbox_evidence(db, message_id):
    from .inbox import review_excerpt

    msg = one(db, "SELECT * FROM mail_messages WHERE id=? AND review=1", (message_id,))
    require(msg, "Choose a message that still needs review.")
    text = review_excerpt(msg)
    items = []
    raw = msg["subject"] + "\n" + msg["body"]
    if not (
        knowledge.VERIFICATION.search(raw)
        or SENSITIVE.search(text["excerpt"])
        or re.search(r"\b(?:password|token|secret|api key)\b", raw, re.I)
    ):
        note = "Partial message" if text["truncated"] else "Message"
        items.append({"id": "message", "text": note + " — " + text["excerpt"]})
        items.append(
            {
                "id": "classification",
                "text": f"Local category is {msg['category']}. "
                + (
                    "The mail provider verified the sender."
                    if msg["verified"]
                    else "The sender is unverified."
                ),
            }
        )
        if msg["job_id"]:
            job = jobs.job_data(db, msg["job_id"])
            role = f"{job['title']} at {job['company']} {job.get('requisition', '')}".strip()
            if not SENSITIVE.search(role) and not knowledge.VERIFICATION.search(role):
                items.append({"id": "linked-role", "text": role[:700]})
    return (
        "What kind of message is this? Flag indications of a different opportunity or a missing match. Do not infer proof of submission.",
        items,
        [msg["job_id"], msg["category"], msg["verified"]],
    )


@tool(owner=True)
def review_evidence(store, purpose: ReviewPurpose, subject_id: str):
    with store.tx(write=False) as db:
        require(purpose in {"qualification", "inbox"}, "Unknown review type.")
        source = qualification_evidence if purpose == "qualification" else inbox_evidence
        question, items, scope = source(db, subject_id)
        return {
            "question": question,
            "configured": purpose in setting(db, "model_settings", {}),
            "items": items,
            "draftable": bool(items),
            "version": fingerprint([purpose, subject_id, scope, question, items]),
        }


@tool(owner=True)
def review_handoff(
    store,
    purpose: ReviewPurpose,
    subject_id: str,
    version: str,
    evidence_ids: list[str],
    route: Literal["dot", "codex"],
):
    preview = review_evidence(store, purpose, subject_id)
    return models.build_handoff(
        route, purpose, selected(preview, version, evidence_ids), question=preview["question"]
    )


def review_suggestion(store, purpose, subject_id, version, evidence_ids, *, provider=None):
    with store.tx(write=False) as db:
        graph.active(db)
    preview = review_evidence(store, purpose, subject_id)
    items = selected(preview, version, evidence_ids)
    result = models.decide(store, purpose, items, question=preview["question"], provider=provider)
    if not result:
        return {"suggestion": None, "evidence": []}
    with store.tx(write=False) as db:
        graph.active(db)
    selected(review_evidence(store, purpose, subject_id), version, evidence_ids)
    return {
        "suggestion": result["text"],
        "evidence": [item for item in items if item["id"] in result["citations"]],
    }


@tool(owner=True)
def suggest_review(
    store, purpose: ReviewPurpose, subject_id: str, version: str, evidence_ids: list[str]
):
    return review_suggestion(store, purpose, subject_id, version, evidence_ids)
