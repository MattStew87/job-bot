import base64
import hashlib
import io
import re
from typing import Annotated, Literal

from pydantic import Field
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from .commands import Input, tool
from .db import Problem, dump, event, key, now, one, require, rows, save_setting, setting
from .requirements import tool_key

Text = Annotated[str, Field(min_length=1, max_length=5000, pattern=r"\S")]
Years = Annotated[float, Field(ge=0, le=120)]


class Profile(Input):
    name: str = ""
    email: str = ""
    phone: str = ""
    location: str = ""
    country: str = ""
    state: str = ""
    links: dict[str, str] = {}
    skills: list[Text] = []
    missing_skills: list[Text] = []
    years_professional: Years | None = None
    years_coding: Years | None = None
    tool_years: dict[Text, Years] = {}
    professional_tool_years: dict[Text, Years] = {}
    production_tool_years: dict[Text, Years] = {}
    employment: list[dict[str, str]] = []
    projects: list[dict[str, str]] = []
    authorized: bool | None = None
    needs_sponsorship: bool | None = None
    reuse_work_status: bool = False
    us_citizen: bool | None = None
    clearance: str | None = None
    can_obtain_clearance: bool | None = None


class Preferences(Input):
    roles: list[Text] = []
    excluded_title_terms: list[Text] = []
    search_notes: str = Field("", max_length=5000)
    locations: list[Text] = []
    arrangements: list[Literal["remote", "hybrid", "onsite"]] = []
    min_salary: int | None = Field(None, ge=0)
    apply_with_missing_terms: bool = False
    max_required_years: Years | None = None
    excluded_companies: list[Text] = []
    employer_daily_limit: int = Field(2, ge=1, le=100)
    employer_total_limit: int = Field(10, ge=1, le=1000)
    priority_companies: list[Text] = []
    referral_companies: list[Text] = []
    hold_score: int = Field(90, ge=0, le=100)
    daily_target: int = Field(40, ge=1, le=200)
    min_score: int = Field(75, ge=0, le=100)
    max_sources: int = Field(12, ge=1, le=250)
    max_grades: int = Field(500, ge=1, le=5000)
    workers: int = Field(4, ge=1, le=8)
    browser_hosts: list[Text] = []
    dot_hosts: list[Text] = []
    approved_hosts: list[Text] = []


def preferences(db):
    return Preferences.model_validate(setting(db, "preferences", {})).model_dump()


def fingerprint(value):
    return hashlib.sha256(dump(value).encode()).hexdigest()


def policy(db):
    resume = (
        setting(db, "resume_tracks", setting(db, "resume"))
        if setting(db, "guided", False)
        else setting(db, "resume")
    )
    return fingerprint([setting(db, "profile", {}), preferences(db), resume])


def authorized(db):
    permissions = setting(db, "permissions", {})
    return permissions.get("applications") is True and permissions.get("policy") == policy(db)


def active_channels(permissions):
    if permissions.get("outreach") is not True:
        return []
    return [name for name in ("email", "linkedin") if name in permissions.get("channels", [])]


def revoke_applications(db):
    save_setting(db, "automatic_applications", False)
    db.execute(
        "UPDATE questions SET suggestion=NULL,evidence=NULL WHERE answer_id IS NULL AND suggestion IS NOT NULL"
    )
    permissions = setting(db, "permissions", {})
    for name in ("applications", "policy"):
        permissions.pop(name, None)
    save_setting(db, "permissions", permissions)


@tool(owner=True)
def candidate_settings(store):
    with store.tx(write=False) as db:
        return {
            "profile": Profile.model_validate(setting(db, "profile", {})).model_dump(),
            "preferences": preferences(db),
            "documents": rows(
                db, "SELECT id,name,kind,approved,created FROM documents ORDER BY created DESC"
            ),
            "resume": setting(db, "resume"),
            "resume_tracks": setting(db, "resume_tracks") if setting(db, "guided", False) else None,
        }


def validate_experience(profile: Profile):
    missing = {tool_key(name) for name in profile.missing_skills}
    skills = {tool_key(name) for name in profile.skills}
    limits = {}
    for facts in (profile.tool_years, profile.professional_tool_years, profile.production_tool_years):
        normalized = {tool_key(name): years for name, years in facts.items()}
        require(len(normalized) == len(facts), "Use one name per tool in each list of years.")
        for name, years in normalized.items():
            require(
                name not in limits or years <= limits[name],
                "Check tool years. Production work counts toward professional time and both count toward the total.",
            )
            if years:
                skills.add(name)
            limits[name] = years
    missing.update(tool_key(name) for name, years in profile.tool_years.items() if years == 0)
    if profile.years_professional is not None:
        require(
            all(
                years <= profile.years_professional
                for facts in (profile.professional_tool_years, profile.production_tool_years)
                for years in facts.values()
            ),
            "Professional time with any tool cannot exceed total professional years.",
        )
    require(
        not skills & missing,
        "A skill cannot be both present and absent.",
    )


@tool(owner=True)
def save_profile(store, profile: Profile):
    from . import knowledge

    value = profile.model_dump()
    validate_experience(profile)
    if profile.email:
        require(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", profile.email), "Check email format.")
    with store.tx() as db:
        if setting(db, "profile") != value:
            save_setting(db, "profile", value)
            knowledge.retire_imported_answers(db, value)
            revoke_applications(db)
            knowledge.recheck_profile(db)
            event(db, "profile_updated")
    return {"saved": True}


@tool(owner=True)
def save_preferences(store, preferences: Preferences):
    from . import jobs

    for host in preferences.browser_hosts + preferences.dot_hosts + preferences.approved_hosts:
        require(re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,}", host), "Use exact lowercase domain names.")
    with store.tx() as db:
        if setting(db, "preferences") != preferences.model_dump():
            save_setting(db, "preferences", preferences.model_dump())
            revoke_applications(db)
            for app in rows(
                db,
                "SELECT * FROM applications WHERE stopped=0 AND applied_at IS NULL AND node_id IS NOT NULL",
            ):
                jobs.sync_route(db, app, jobs.job_data(db, app["job_id"]), preferences.model_dump())
            event(db, "preferences_updated")
    return {"saved": True}


def read_pdf(data):
    require(0 < len(data) <= 10 * 1024 * 1024 and data.startswith(b"%PDF-"), "Choose a PDF up to 10 MB.")
    try:
        reader = PdfReader(io.BytesIO(data))
        require(
            not reader.is_encrypted and 0 < len(reader.pages) <= 100,
            "Use an unencrypted PDF of 1 to 100 pages.",
        )
        return "\n".join((p.extract_text() or "")[:12000] for p in reader.pages)[:80000]
    except (PdfReadError, OSError, KeyError, IndexError, TypeError):
        raise Problem("Could not read the PDF.") from None


@tool(owner=True)
def add_document(
    store, name: Text, content: str, kind: Literal["resume", "attachment", "evidence"] = "resume"
):
    require(re.fullmatch(r"[^\\/:*?\"<>|\r\n]{1,150}\.pdf", name, re.I), "Choose a plain PDF filename.")
    data = base64.b64decode(content, validate=True)
    read_pdf(data)
    digest = hashlib.sha256(data).hexdigest()
    with store.tx() as db:
        existing = one(db, "SELECT id FROM documents WHERE digest=?", (digest,))
        if existing:
            return {"id": existing[0], "duplicate": True}
        doc_id = key()
        db.execute(
            "INSERT INTO documents VALUES(?,?,?,?,?,0,?)", (doc_id, name, kind, data, digest, now())
        )
        event(db, "document_added", doc_id)
        return {"id": doc_id, "duplicate": False}


@tool(owner=True)
def get_document(store, document_id: str):
    with store.tx(write=False) as db:
        row = one(db, "SELECT name,content FROM documents WHERE id=?", (document_id,))
        require(row, "Document not found.")
        return {"name": row["name"], "content": base64.b64encode(row["content"]).decode()}


@tool(owner=True)
def approve_document(store, document_id: str, approved: bool):
    with store.tx() as db:
        doc = one(db, "SELECT * FROM documents WHERE id=?", (document_id,))
        require(doc, "Document not found.")
        db.execute("UPDATE documents SET approved=? WHERE id=?", (approved, document_id))
        if not approved:
            from .outreach import revoke_pending

            revoke_pending(db, document_id=document_id)
        if doc["kind"] == "resume" and (approved or setting(db, "resume") == document_id):
            save_setting(db, "resume", document_id if approved else None)
            if not setting(db, "guided", False):
                revoke_applications(db)
        if not approved and document_id in setting(db, "resume_tracks", {}).values():
            revoke_applications(db)
        event(db, "document_approved" if approved else "document_withdrawn", document_id)
        return {"approved": approved}


def approved_resume(db):
    return one(
        db,
        "SELECT id,name,digest FROM documents WHERE id=? AND kind='resume' AND approved=1",
        (setting(db, "resume"),),
    )
