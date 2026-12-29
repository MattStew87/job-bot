"""Project historical records into local history. Never recreate a prior lease or approval."""

import base64
import re
from collections import Counter, defaultdict

from . import config, jobs, network, outreach, postings, sources
from .db import dump, key, now, one, require
from .observation import receipt_text

UNCERTAIN = "Career Desk history needs verification before any further application."


def _date(item):
    return next(
        (
            item[name]
            for name in ("updated_at", "received_at", "created_at", "applied_at")
            if item.get(name)
        ),
        0,
    )


def _by_job(items):
    grouped = defaultdict(dict)
    for item in items:
        grouped[item["job_id"]][item["id"]] = item
    return {job_id: sorted(items.values(), key=_date) for job_id, items in grouped.items()}


def _positive(item, job):
    text = " ".join(item.get("text", "").split())
    if item["kind"] == "email_receipt":
        return bool(item.get("message_id")) and text in {"", "Application receipt matched in email"}
    if item["kind"] == "submitted" and text.lower() in {"received", "submitted"}:
        return True
    return receipt_text(text, job)


class History:
    def __init__(self, db, records, mapping, notices):
        self.db = db
        self.map = mapping
        self.notices = notices
        self.evidence = _by_job(records["evidence"])
        self.interviews = _by_job(records["interviews"])
        self.shared_apply = Counter(item.get("apply_url") for item in records["jobs"])
        self.contact_jobs = {
            row["id"]: row["job_ids"][0] for row in records["contacts"] if len(row["job_ids"]) == 1
        }
        self.messages = defaultdict(set)
        for category in ("evidence", "correspondence"):
            for row in records[category]:
                if mid := row.get("message_id"):
                    self.messages[mid].add(
                        (row.get("job_id"), row.get("category"), row.get("received_at"))
                    )
        if self.messages:
            self._check_previous_messages()

    def _check_previous_messages(self):
        confirmed = []
        for mid, job, category, received, applied in self.db.execute(
            """SELECT json_extract(r.record,'$.message_id'), json_extract(r.record,'$.job_id'),
                      json_extract(r.record,'$.category'), json_extract(r.record,'$.received_at'),
                      a.applied_at
               FROM legacy_records r LEFT JOIN proofs p
                 ON r.category='evidence' AND p.kind='career_desk' AND p.ref=r.legacy_id
               LEFT JOIN applications a ON a.job_id=p.job_id
               WHERE r.category IN ('evidence','correspondence')"""
        ):
            if mid in self.messages:
                self.messages[mid].add((job, category, received))
                if applied:
                    confirmed.append((mid, job, applied))
        require(
            all(self._matches_receipt(*proof) for proof in confirmed),
            "Correspondence conflicts with a previously imported receipt.",
        )

    def _matches_receipt(self, message_id, job, applied):
        return all(
            linked == job
            and (category is None or (category == "receipt" and applied <= (received or 0) <= now()))
            for linked, category, received in self.messages[message_id]
        )

    def insert(self, category, item):
        if category == "jobs":
            return self.job(item)
        if category == "applications":
            return self.application(item)
        if category == "documents":
            return self.document(item)
        if category == "sources":
            return self.registration(item)
        if category == "contacts":
            return self.contact(item)
        if category == "correspondence":
            return self.message(item)
        if category in {"interviews", "evidence"}:
            return self.map["jobs"][item["job_id"]], False
        return None, False

    def job(self, item):
        db = self.db
        data = {k: v for k, v in item.items() if k != "id"}
        if data.get("apply_url") and self.shared_apply[data["apply_url"]] > 1:
            data.pop("apply_url")
            self.notices["shared_application_link_ignored"] += 1
        try:
            data = jobs.normalize_job(data)
        except ValueError:
            data["manual"] = True
            self.notices["manual_posting_only"] += 1
        data["trusted_source"] = False
        employer = jobs.employer_id(data["company"])
        require(employer, "Review the legacy employer name.")
        aliases = jobs.aliases(data)
        matches = {
            row[0]
            for alias in aliases
            if (row := one(db, "SELECT job_id FROM identities WHERE alias=?", (alias,)))
        }
        require(
            len(matches) <= 1, "Legacy posting identities conflict. Reconcile the original links first."
        )
        matched = bool(matches)
        if matched:
            job_id = matches.pop()
            saved = one(db, "SELECT employer,title FROM jobs WHERE id=?", (job_id,))
            require(
                saved["employer"] == employer and saved["title"].casefold() == data["title"].casefold(),
                "Legacy posting identity conflicts with an existing opening.",
            )
        else:
            job_id = key()
            db.execute("INSERT OR IGNORE INTO companies VALUES(?,?)", (employer, data["company"]))
            grade = {
                "imported": True,
                "decision": "insufficient",
                "score": 0,
                "reasons": ["Imported history. Reassess the current posting before use."],
                "questions": [],
            }
            db.execute(
                """INSERT INTO jobs(id,employer,title,data,manual,decision,score,grade,created,updated)
                   VALUES(?,?,?,?,?,'insufficient',0,?,?,?)""",
                (
                    job_id,
                    employer,
                    data["title"],
                    dump(data),
                    bool(data.get("manual")),
                    dump(grade),
                    now(),
                    now(),
                ),
            )
            closed = data["closed"]
            db.execute(
                """INSERT INTO applications(job_id,strategy,stage,stopped,created,updated)
                       VALUES(?,?,?,?,?,?)""",
                (
                    job_id,
                    jobs.strategy(data, config.preferences(db)),
                    "closed" if closed else "review",
                    closed,
                    now(),
                    now(),
                ),
            )
        db.executemany("INSERT OR IGNORE INTO identities VALUES(?,?)", ((a, job_id) for a in aliases))
        if not aliases:
            self.notices["missing_posting_identity"] += 1
        return job_id, matched

    def document(self, item):
        data = item.get("content_base64")
        if not data:
            self.notices["document_metadata_only"] += 1
            return None, False
        if prior := one(self.db, "SELECT id FROM documents WHERE digest=?", (item["sha256"],)):
            return prior[0], True
        raw = base64.b64decode(data, validate=True)
        try:
            config.read_pdf(raw)
            require(
                re.fullmatch(r'[^\\/:*?"<>|\x00-\x1f]{1,150}\.pdf', item["name"], re.I),
                "Unsafe filename.",
            )
        except ValueError:
            self.notices["document_unavailable"] += 1
            return None, False
        doc = key()
        self.db.execute(
            "INSERT INTO documents VALUES(?,?,'resume',?,?,0,?)",
            (doc, item["name"], raw, item["sha256"], _date(item)),
        )
        return doc, False

    def registration(self, item):
        try:
            source = sources.Source.model_validate({k: item[k] for k in ("name", "kind", "locator")})
            locator = (
                postings.public_url(source.locator)
                if source.kind in {"careers", "rss"}
                else source.locator
            )
            if prior := one(
                self.db, "SELECT id FROM sources WHERE kind=? AND locator=?", (source.kind, locator)
            ):
                return prior[0], True
            return sources.register(self.db, source, "career_desk"), False
        except ValueError:
            self.notices["unsupported_registration"] += 1
            return None, False

    def application(self, item):
        db = self.db
        old = item["job_id"]
        job_id = self.map["jobs"][old]
        app = jobs.application(db, job_id)
        if app["applied_at"]:
            self.notices["prior_history_preserved"] += 1
            return job_id, True
        require(
            not app["node_id"] and not jobs.outstanding(db, job_id),
            "Reconcile the existing local application before merging this history.",
        )
        date = item.get("applied_at")
        job = jobs.job_data(db, job_id)
        proofs = [
            row
            for row in self.evidence.get(old, [])
            if date
            and date <= row.get("created_at", date) <= now()
            and _positive(row, job)
            and ("message_id" not in row or self._matches_receipt(row["message_id"], old, date))
        ]
        confirmed = bool(
            date
            and date <= now()
            and item["submission_state"] in {"confirmed", "confirmed_manual"}
            and item["status"] != "uncertain"
            and proofs
        )
        stage = {
            "interview": "interview",
            "rejected": "rejected",
            "offer": "offer",
            "withdrawn": "closed",
        }.get(item["status"], "applied" if confirmed else "awaiting_confirmation")
        stamp = _date(item)
        doc_id = self.map["documents"].get(item.get("document_id"))
        attempt = key()
        db.execute(
            """INSERT INTO attempts(id,job_id,state,stamp,created,dispatched,resolved)
                      VALUES(?,?,?,'career_desk',?,?,?)""",
            (
                attempt,
                job_id,
                "confirmed" if confirmed else "uncertain",
                date or stamp,
                date,
                stamp if confirmed else None,
            ),
        )
        if confirmed:
            for row in proofs:
                detail = {"evidence": row.get("text", "Historical receipt"), "source": row["kind"]}
                if "url" in row:
                    detail["url"] = row["url"]
                db.execute(
                    "INSERT INTO proofs VALUES(?,?,?,'career_desk',?,?,?)",
                    (key(), job_id, attempt, row["id"], dump(detail), _date(row) or date),
                )
        else:
            self.notices["verify_submission"] += 1
        interview = None
        for row in self.interviews.get(old, []):
            kind = "assessment" if row["kind"] == "assessment" else "interview"
            interview = row.get("stage") or interview
            at = _date(row)
            db.execute(
                "INSERT INTO outcome_events(job_id,kind,interview_stage,at) VALUES(?,?,?,?)",
                (job_id, kind, row.get("stage"), at),
            )
            stamp = max(stamp, at)
        if stage == "interview":
            interview = interview or "needs_scheduling"
        else:
            interview = None
        if stage in {"interview", "offer", "rejected", "closed"}:
            db.execute(
                "INSERT INTO outcome_events(job_id,kind,interview_stage,at) VALUES(?,?,?,?)",
                (job_id, "rejection" if stage == "rejected" else stage, interview, stamp),
            )
        db.execute(
            """UPDATE applications SET stage=?,stopped=1,blocker=?,resume_id=?,attempted_at=?,
                      applied_at=?,interview_stage=?,created=?,updated=? WHERE job_id=?""",
            (
                stage,
                None if confirmed else UNCERTAIN,
                doc_id,
                date,
                date if confirmed else None,
                interview,
                date or stamp,
                stamp,
                job_id,
            ),
        )
        return job_id, False

    def contact(self, item):
        db = self.db
        profile = network._url(item["url"])
        address = outreach.email_address(item.get("email"))
        identities = set()
        if profile:
            identities.add("web:" + profile)
        if address:
            identities.add("email:" + address)
        existing = {
            row[0]
            for ident in identities
            if (
                row := one(db, "SELECT contact_id FROM networking_identities WHERE identity=?", (ident,))
            )
        }
        require(len(existing) <= 1, "Contact identities conflict with existing people.")
        matched = bool(existing)
        if matched:
            contact = existing.pop()
        else:
            contact = key()
            db.execute(
                "INSERT INTO networking_contacts VALUES(?,?,?)", (contact, item["name"], _date(item))
            )
        db.executemany(
            "INSERT OR IGNORE INTO networking_identities VALUES(?,?)",
            ((ident, contact) for ident in identities),
        )
        if item.get("status", "").lower() not in {
            "new",
            "prospect",
            "found",
            "researching",
            "to_contact",
        }:
            self._conversation(contact, item["id"], _date(item))
        return contact, matched

    def _conversation(self, contact, legacy_id, at):
        job = self.map["jobs"].get(self.contact_jobs.get(legacy_id))
        require(
            not one(
                self.db,
                """SELECT 1 FROM networking_conversations n JOIN outreach_drafts d ON d.conversation_id=n.id
                            WHERE n.contact_id=? AND d.state IN ('review','approved')""",
                (contact,),
            ),
            "Review existing pending outreach before merging this contact history.",
        )
        self.db.execute(
            "INSERT OR IGNORE INTO networking_conversations VALUES(?,?,?,?)",
            (key(), contact, job, at),
        )

    def message(self, item):
        if item["category"] == "networking":
            contact = self.map["contacts"][item["contact_id"]]
            self._conversation(contact, item["contact_id"], _date(item))
            return contact, False
        old = item.get("job_id")
        if not old:
            return None, False
        db = self.db
        job_id = self.map["jobs"][old]
        identifier = "career_desk:" + config.fingerprint(item["message_id"])
        if prior := one(db, "SELECT job_id FROM mail_messages WHERE id=?", (identifier,)):
            require(prior[0] == job_id, "Correspondence conflicts with an existing mapping.")
            return job_id, True
        at = _date(item)
        thread = "career_desk:" + config.fingerprint(item.get("thread_id", item["message_id"]))
        db.execute(
            """INSERT INTO mail_threads VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET
                    first_seen=min(first_seen,excluded.first_seen),latest=max(latest,excluded.latest)""",
            (thread, at, at),
        )
        db.execute(
            """INSERT INTO mail_messages(id,thread_id,sender,verified,received_at,subject,body,links,category,job_id,review,linked_by)
                   VALUES(?,?,'',0,?,'Career Desk correspondence (metadata only)','','[]',?,?,0,'career_desk')""",
            (identifier, thread, at, item["category"], job_id),
        )
        return job_id, False
