import re
from email.utils import parseaddr
from typing import NamedTuple
from urllib.parse import parse_qs, urlsplit, urlunsplit

from .config import fingerprint


def legacy_mail_id(identifier: str) -> str:
    return "career_desk:" + fingerprint(identifier)


_ADDRESS = re.compile(
    r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+",
    re.ASCII | re.I,
)
_ATS_DOMAINS = ("greenhouse-mail.io", "ashbyhq.com", "lever.co", "myworkday.com", "smartrecruiters.com")
_LINKEDIN_DOMAIN = "linkedin.com"
_WELLFOUND_DOMAIN = "wellfound.com"
_HANDSHAKE_DOMAIN = "joinhandshake.com"
_BOARD_DOMAINS = (_WELLFOUND_DOMAIN, _HANDSHAKE_DOMAIN, _LINKEDIN_DOMAIN, "indeed.com")
_PERSONAL_MAIL = {
    "gmail.com",
    "googlemail.com",
    "hotmail.com",
    "icloud.com",
    "outlook.com",
    "yahoo.com",
    "proton.me",
    "protonmail.com",
}
_URL = re.compile(r"https://[^\s<>\[\]\"']{1,2000}", re.I)
_VERIFICATION = re.compile(
    r"\b(?:verification|security|authentication|activation|confirmation|sign[ -]?in|log[ -]?in|access|"
    r"one[ -]time)\s+(?:code|pin|password|pass[ -]?code)\b|\b(?:OTP|passcode|"
    r"(?:verify|confirm|activate) (?:your |this )?(?:email|account|identity)|"
    r"(?:email|account|identity) verification|"
    r"(?:two[ -]factor|2FA|multi[ -]factor) (?:authentication|code)|temporary (?:code|pin|password))\b",
    re.I,
)
_CODE = re.compile(
    r"(?<![\w-])(?=[A-Z0-9]{4,12}(?![\w-]))(?=[A-Z0-9]*\d)[A-Z0-9]{4,12}(?![\w-])",
    re.I,
)
_CODE_CONTEXT = re.compile(
    r"\b(?:enter|use|provide|type|copy|paste) (?:[\w -]{0,42})?\b(?:code|pin)\b|"
    r"\b(?:code|pin)(?:\s+(?:is|below|above|expires|will expire)\b|\s*[:=])",
    re.I,
)
_QUOTE_BOUNDARY = re.compile(
    r"^\s*(?:On .{2,250}wrote:|[- ]*(?:Forwarded|Original) [Mm]essage[- ]*|"
    r"Begin forwarded message:)\s*$",
    re.I,
)
_HYPOTHETICAL = re.compile(r"\b(?:if|may|might|could(?! you\b)|should you|in the event)\b", re.I)
_ATS_NOTICE = re.compile(
    r"\b(?:application (?:status|update|decision)|update (?:on|about|regarding) your application)\b",
    re.I,
)
_ACTION_REQUEST = re.compile(
    r"\b(?:(?:assessment|coding challenge|technical test) (?:deadline|reminder|due)|"
    r"(?:share|provide|send|submit) (?:us )?your availability|"
    r"(?:schedule|arrange|book) (?:a |an )?(?:quick |short |brief |phone |video )?"
    r"(?:call|conversation|chat|screen)|invitation to (?:talk|chat|connect))\b",
    re.I,
)
_UNCLEAR_FIT = re.compile(
    r"\b(?:unfortunately|your (?:experience|background|qualifications|profile|skills))\b"
    r"[^.!?]{0,100}\b(?:not|\w+n['’]t)\b[^.!?]{0,40}\b(?:fit|match|meet|align|qualify)\b",
    re.I,
)
_PROMOTION = re.compile(r"\b(?:newsletter|webinar|(?:career|job|interview) tips|job alerts?)\b", re.I)
_AWAY = re.compile(r"^(?:automatic reply|auto[- ]?reply|out of (?:the )?office)\b", re.I)
_DENIED = re.compile(
    r"\b(?:(?:not|no|never|awaiting|pending|haven['’]t|hasn['’]t)\s+(?:\w+\s+){0,5}"
    r"interview confirmation|interview confirmation (?:is |was )?(?:pending|needed|required|missing|not received))\b|"
    r"\b(?:not|never|cannot|unable|\w+n['’]t)\s+(?:(?:to|be)\s+)?"
    r"(?:mov(?:e|ing) forward|proceed(?:ing)?|continu(?:e|ing))\b[^.!?]{0,100}"
    r"\b(?:until|unless|pending|without)\b|"
    r"\b(?:not|never|cannot|unable|no longer|\w+n['’]t)\s+(?:[\w'-]+\s+){0,4}"
    r"(?:receiv(?:e|ed) your application|offer you (?:the (?:position|role)|employment|a (?:job|position))|"
    r"job offer|offer (?:letter|of employment)|(?:schedule|arrange|confirm) (?:an? )?interview)\b|"
    r"\bapplication (?:was |has |is )?(?:not|never|hasn['’]t|wasn['’]t) "
    r"(?:yet |been |successfully |actually ){0,3}(?:received|submitted)\b|"
    r"\b(?:application (?:is |remains |was )?(?:incomplete|unfinished|still in draft)|"
    r"(?:finish|complete|submit) (?:your|the) application|(?:click|press|select) [\"'‘“]?submit)\b|"
    r"\b(?:offer|interview|invitation|application) (?:was |is |has |been ){0,3}"
    r"(?:withdrawn|rescinded|retracted|cancell?ed|expired|revoked)\b|"
    r"\b(?:withdraw|rescind|retract|cancel|revoke)(?:ing|led|ed)? (?:your |the |this |our |job ){0,3}"
    r"(?:offer|interview|invitation|application)\b",
    re.I,
)
_OPT_OUT = re.compile(
    r"\b(?:(?:don['’]t|do not|never)\s+(?:(?:contact|email|message) me|reach out|follow up)|"
    r"stop (?:contacting|emailing|messaging) me|remove me from (?:your|this|the) (?:mailing |contact )?list|"
    r"no (?:more|further) (?:emails?|messages?|contact)|unsubscribe me)\b|"
    r"^\s*(?:please )?(?:unsubscribe|stop|opt out)[.! ]*$",
    re.I,
)
_OUTCOMES = (
    (
        "rejection",
        re.compile(
            r"\b(?:regret to inform|your application was (?:not selected|unsuccessful)|"
            r"we (?:have |just )?hired someone (?:else )?for (?:this|the) (?:position|role)|"
            r"(?:this|the) (?:position|role) (?:has been filled|is no longer available)|"
            r"(?:have )?decided not to (?:move forward|proceed|continue)|"
            r"(?:we|and|unfortunately) (?:will not|won['’]t|cannot|can['’]t|are unable to) (?:be )?"
            r"(?:mov(?:e|ing) forward|proceed(?:ing)?|continu(?:e|ing))|"
            r"(?:we|unfortunately) (?:are going|(?:have )?decided to go) in "
            r"(?:a (?:different|new) direction|a direction that better fits)|"
            r"(?:move|moved|moving|proceed|proceeded|proceeding) (?:ahead |forward )?with "
            r"(?:another|other|different) (?:candidates?|applicants?)|(?:were|have been) not selected|"
            r"no longer under consideration)\b",
            re.I,
        ),
    ),
    (
        "offer",
        re.compile(
            r"\b(?:offer you the (?:position|role)|offer you (?:employment|a (?:job|position))|"
            r"(?:your |formal )job offer|offer letter|offer of employment)\b",
            re.I,
        ),
    ),
    (
        "interview",
        re.compile(
            r"\b(?:interview (?:invitation|request|confirmation|confirmed|scheduled)|invitation to interview|"
            r"are you available for (?:an? )?(?:[^.\n]{0,30} )?interview|"
            r"(?:schedule|confirm|book|arrange|invite you to) (?:[^.\n]{0,45} )?interview|"
            r"invite you (?:to|for) (?:an? )?(?:[^.\n]{0,30} )?interview)\b",
            re.I,
        ),
    ),
    (
        "assessment",
        re.compile(
            r"\b(?:assessment invitation|"
            r"(?:complete|take|start|submit) (?:[^.\n]{0,45} )?"
            r"(?:assessment|coding challenge|technical test|take[- ]home (?:test|exercise|assignment)))\b",
            re.I,
        ),
    ),
    (
        "receipt",
        re.compile(
            r"\b(?:thank(?:s| you) (?:again )?for applying|"
            r"(?:have |successfully )?received your application|"
            r"your application (?:has been |was )?(?:received|submitted)|"
            r"application (?:was )?(?:received|submitted|confirmation))\b",
            re.I,
        ),
    ),
)
_ALERT = re.compile(
    r"\b(?:job alerts?|recommended jobs|new jobs|jobs (?:for you|matching|that match)|jobs digest)\b",
    re.I,
)
_WELLFOUND_ALERT = re.compile(r"^new job:\s+.+\s+[-–—]\s+wellfound$", re.I)
_LINKEDIN_ALERT = re.compile(
    r"^(?:you may be a fit for .+\s+[-–—]\s+actively recruiting|.+\s+at\s+.+\s+and\s+\d+\s+more jobs?)$",
    re.I,
)
_DIRECT_RECRUITER = re.compile(
    r"\b(?:"
    r"your (?:background|experience) caught my (?:eye|attention)|"
    r"speak with you about|"
    r"interested in (?:the )?[^.\n]{2,90} (?:role|position|opening)|"
    r"(?:interested in|open to) (?:a |an )?(?:new )?(?:role|position|opportunity)|"
    r"I (?:came across|reviewed|found) your (?:profile|resume)|"
    r"I(?: am|'m) (?:a |the )?recruiter|"
    r"(?:sent you|received) (?:a |an |new )?InMail)\b",
    re.I,
)
_RECRUITER = re.compile(
    r"\b(?:recruiter|recruiting|talent acquisition|job opportunit(?:y|ies)|"
    r"(?:another|new) opening|(?:opportunity|opening): )\b",
    re.I,
)
_CAREER_WELCOME = re.compile(
    r"\b(?:careers|(?:career|candidate) (?:site|portal|account|profile)|talent community)\b",
    re.I,
)
_LINKEDIN_PROMOTION = re.compile(
    r"\b(?:(?:weekly|this week(?:['’]s)?) (?:hiring|job market|job) trends|"
    r"Premium [^\n]{0,35}(?:perks|benefits)|(?:perks|benefits) [^\n]{0,35}Premium)\b",
    re.I,
)
_REQ = re.compile(
    r"\b(?:req(?:uisition)?(?:\s+(?:id|number|no\.?))?|(?:job|posting)\s+id)"
    r"(?:\s*[:#=]\s*|\s+)([A-Z0-9][A-Z0-9_.-]{0,39})(?![\w.-])",
    re.I,
)
_ROLE = re.compile(
    r"\b(?:application for|received your application for|thank(?:s| you) for applying (?:for|to)|"
    r"interest in|interview for|apply(?:ing)? for)\s+(?:the |our )?"
    r"([^\n:;!?]{2,120}?)(?:\s+(?:position|role|opening))?"
    r"\s+(?:at|with)\s+([^\n;!?]{2,120}?)(?=[ \t]*[,!.;?]|[ \t]+and for\b|[ \t]*$)",
    re.I | re.M,
)
_ROLE_ONLY = re.compile(
    r"\b(?:application for|thank(?:s| you) for applying (?:for|to)|interview for|for the)\s+(?:the |our )?"
    r"([^\n:;!?]{2,120}?)\s+(?:position|role|opening)(?=\s*[,!.;?]|\s*$)",
    re.I,
)
_BARE_ROLE = re.compile(
    r"\b(?:application for|candidacy for|thank(?:s| you) for applying for|interview for)\s+(?:the |our )?"
    r"([^\n:;!?]{2,120}?)(?:\s+(?:position|role|opening))?(?=\s*[,!.;?]|\s*$)",
    re.I | re.M,
)
_ROLE_LINE = re.compile(
    r"^\s*(?:job title|role|position|application (?:received|submitted|confirmation)|"
    r"interview invitation|assessment invitation|(?:another|new) opening|opportunity)\s*[:\-–—]\s*(.{2,120})\s*$",
    re.I | re.M,
)


def address(value: str) -> str:
    if not isinstance(value, str) or any(mark in value for mark in "\r\n\x00"):
        return ""
    try:
        parsed = parseaddr(value, strict=True)[1]
    except (TypeError, ValueError):
        return ""
    return parsed.lower() if _ADDRESS.fullmatch(parsed) else ""


def _domain(value: str) -> str:
    return address(value).rpartition("@")[2]


def _within(domain: str, parent: str) -> bool:
    return bool(domain and parent) and (domain == parent or domain.endswith("." + parent))


def _text(message: dict) -> tuple[str, str]:
    lines = []
    for line in message.get("body", "").splitlines():
        if _QUOTE_BOUNDARY.fullmatch(line):
            break
        if not line.lstrip().startswith(">"):
            lines.append(line)
    return message.get("subject", "").strip(), "\n".join(lines)


def contains_verification(subject: str, body: str) -> bool:
    text = subject + "\n" + body
    return bool(_VERIFICATION.search(text) or (_CODE_CONTEXT.search(text) and _CODE.search(text)))


def interview_notice(subject: str, body: str) -> bool:
    """Preserve an interview review signal without storing meeting credentials."""
    subject, body = _text({"subject": subject, "body": body})
    return bool(re.search(r"\binterview\b", subject + "\n" + body, re.I))


def opts_out(message: dict) -> bool:
    subject, body = _text(message)
    request = re.sub(r"^please\s+", "", subject, flags=re.I).rstrip(".! ")
    return bool(
        _OPT_OUT.search(body)
        or _OPT_OUT.fullmatch(body.strip().partition("\n")[0])
        or _OPT_OUT.fullmatch(request)
    )


def _linkedin_digest(message, subject, body):
    return _within(_domain(message.get("sender", "")), _LINKEDIN_DOMAIN) and (
        _LINKEDIN_PROMOTION.search(subject)
        or re.search(r"\bhired near you\b", subject, re.I)
        and re.search(r"\bjob trends from the past week\b", body, re.I)
    )


def _direct_text(subject, body):
    sentences = re.split(r"(?<=[.!?])\s+|\n", body)
    return subject + "\n" + "\n".join(line for line in sentences if not _HYPOTHETICAL.search(line))


def possible_update(message: dict) -> bool:
    subject, body = _text(message)
    if _AWAY.search(subject):
        return False
    text = subject + "\n" + body
    if any(pattern.search(text) for _, pattern in _OUTCOMES):
        return True
    if _DENIED.search(text) and not _linkedin_digest(message, subject, body):
        return True
    sender = _domain(message.get("sender", ""))
    return bool(
        any(_within(sender, domain) for domain in _ATS_DOMAINS)
        and not _PROMOTION.search(subject)
        and (
            _ATS_NOTICE.search(text)
            or _UNCLEAR_FIT.search(text)
            or _ACTION_REQUEST.search(_direct_text(subject, body))
        )
    )


def _board_alert(sender, subject, body):
    if not subject:
        return False
    text = " ".join(body.casefold().split())
    if _within(sender, _WELLFOUND_DOMAIN):
        return bool(_WELLFOUND_ALERT.fullmatch(subject))
    if _within(sender, _LINKEDIN_DOMAIN):
        return bool(_LINKEDIN_ALERT.fullmatch(subject)) or (
            "job alert" in text and "view job" in text and "see all jobs" in text
        )
    if _within(sender, _HANDSHAKE_DOMAIN):
        return ("job recommendations" in text and "view job" in text) or (
            "new matches for your" in text and "view more jobs" in text
        )
    return False


def followup_needs_reply(message):
    _, body = _text(message)
    return bool(_ACTION_REQUEST.search(body) or "?" in body)


def classify(message: dict) -> str:
    subject, body = _text(message)
    if message.get("verification") is True or contains_verification(subject, body):
        return "verification"
    if _AWAY.search(subject):
        return "other"
    interview_reply = re.match(r"^re\s*:.*\binterview\b", subject, re.I)
    if re.match(r"^(?:re|fwd?)\s*:", subject, re.I):
        subject = ""
    if _ALERT.search(subject):
        return "alert"
    if _DENIED.search(subject + "\n" + body):
        return "other"
    direct = _direct_text(subject, body)
    outcomes = [category for category, pattern in _OUTCOMES if pattern.search(direct)]
    if "rejection" in outcomes and (
        _ACTION_REQUEST.search(direct)
        or any(kind in outcomes for kind in ("offer", "interview", "assessment"))
    ):
        return "other"
    if outcomes == ["receipt"] and (_UNCLEAR_FIT.search(direct) or _ACTION_REQUEST.search(direct)):
        return "other"
    if outcomes:
        return outcomes[0]
    if interview_reply or (
        not _PROMOTION.search(subject)
        and re.search(r"\binterview (?:follow[- ]?up|scheduling|availability)\b", subject, re.I)
    ):
        return "followup"
    if _board_alert(_domain(message.get("sender", "")), subject, body):
        return "alert"
    text = subject + "\n" + body
    if _DIRECT_RECRUITER.search(text):
        return "recruiter"
    if (
        re.search(r"\bwelcome\b", subject, re.I)
        and _CAREER_WELCOME.search(text)
        or _linkedin_digest(message, subject, body)
    ):
        return "other"
    if _RECRUITER.search(text):
        return "recruiter"
    return "other"


def _key(value: str) -> str:
    return " ".join(re.findall(r"[\w+#]+", value.casefold()))


def _host(url: str) -> str:
    try:
        parsed = urlsplit(url)
        return parsed.hostname or "" if parsed.scheme == "https" and not parsed.username else ""
    except ValueError:
        return ""


def _named_in(name: str, text: str) -> bool:
    key = _key(name)
    return bool(key) and f" {key} " in f" {_key(text)} "


_PAREN_REQ = re.compile(r"\(\s*#?((?=[A-Z0-9_.-]*\d)[A-Z0-9][A-Z0-9_.-]{1,39})\s*\)", re.I)
_COMPANY_ROLE = re.compile(
    r"\b(?:thank(?:s| you) for applying|received your application) to "
    r"([^\n.;!?]{2,100}?) for (?:the )?([^\n.;!?]{2,120}?)(?: (?:role|position|opening))?(?=[.;!?\n]|$)",
    re.I,
)
_FOLLOWUP = re.compile(r"\b(?:interview|schedule|scheduling|availability|assessment)\b", re.I)


class Correlation(NamedTuple):
    job_id: str | None = None
    current: bool = False
    receipt_for: str | None = None


def requisitions(text: str) -> set[str]:
    reqs = {match.rstrip(".").casefold() for match in _REQ.findall(text)}
    reqs.update(match.casefold() for match in _PAREN_REQ.findall(text))
    return reqs


def _references(message, text):
    reqs = requisitions(text)
    if message.get("requisition"):
        reqs.add(message["requisition"].strip().casefold())

    def punctuation(match):
        return "." if match[0].endswith(".") else ""

    clean = _PAREN_REQ.sub("", _REQ.sub(punctuation, text))
    clean = re.sub(r"[ \t]+", " ", clean)
    clean = re.sub(r" *, *(?=[,.!?]|(?:at|with)\b|$)", " ", clean, flags=re.I | re.M)
    clean = re.sub(r" +([.!?,])", r"\1", clean)
    clean = re.sub(r"(?<!\bSr)(?<!\bJr)\. +", "\n", clean)
    pairs = _ROLE.findall(clean)
    companies = {_key(company) for _, company in pairs}
    remaining = _ROLE.sub("", clean)
    roles = {_key(role) for role, _ in pairs} | {_key(role) for role in _ROLE_ONLY.findall(remaining)}
    roles |= {_key(role) for role in _BARE_ROLE.findall(remaining)}
    roles |= {_key(role) for role in _ROLE_LINE.findall(clean)}
    for company, role in _COMPANY_ROLE.findall(remaining):
        companies.add(_key(company))
        roles.add(_key(role))
    return reqs, companies, roles


def _sender_supports(job, sender_domain, text, in_thread):
    domain = job.get("employer_domain") or _host(job.get("url", ""))
    if not isinstance(domain, str):
        return False
    domain = domain.casefold().rstrip(".")
    if (
        domain in _PERSONAL_MAIL
        or "." not in domain
        or re.fullmatch(r"(?:ac|co|com|edu|gov|net|org)\.[a-z]{2}", domain)
    ):
        return False
    shared_site = any(
        _within(domain, shared) for shared in (*_ATS_DOMAINS, *_BOARD_DOMAINS, "greenhouse.io")
    )
    if not shared_site and _within(sender_domain, domain):
        return True
    return any(_within(sender_domain, domain) for domain in _ATS_DOMAINS) and (
        in_thread or _named_in(job["company"], text)
    )


def correlate(message: dict, jobs: list[dict]) -> Correlation:
    """Identify correspondence separately from evidence about the current attempt."""
    sender_domain = _domain(message.get("sender", ""))
    received_at = message.get("received_at")
    if message.get("sender_verified") is not True or not sender_domain or type(received_at) is not int:
        return Correlation()
    kind = classify(message)
    subject, body = _text(message)
    text = subject + "\n" + body
    thread = message.get("thread_id")
    linked = {job["id"] for job in jobs if thread and thread in job.get("thread_ids", [])}
    if kind in {"alert", "verification"}:
        return Correlation()
    if kind == "other" and (len(linked) != 1 or possible_update(message) or not _FOLLOWUP.search(text)):
        return Correlation()
    reqs, companies, roles = _references(message, text)
    if len(reqs) > 1 or len(roles) > 1 or len(companies) > 1:
        return Correlation()
    if kind == "recruiter" and not (reqs or roles):
        return Correlation()
    different_opening = reqs and roles and kind in {"interview", "recruiter", "assessment"}
    if len(linked) > 1 and not different_opening:
        return Correlation()

    matches = []
    attempted = []
    for job in jobs:
        in_thread = job["id"] in linked
        if linked and not in_thread and not different_opening:
            continue
        if (
            companies
            and _key(job["company"]) not in companies
            or roles
            and _key(job["title"]) not in roles
        ):
            continue
        if reqs and (job.get("requisition") or "").casefold() not in reqs:
            continue
        if not _sender_supports(job, sender_domain, text, in_thread):
            continue
        dates = [t for t in (job.get("attempted_at"), job.get("applied_at")) if type(t) is int]
        current = bool(dates and max(dates) <= received_at)
        if in_thread or roles or reqs:
            proof = job["id"] if kind == "receipt" and current else None
            candidate = Correlation(job["id"], current, proof)
            matches.append(candidate)
            if dates:
                attempted.append(candidate)
        elif kind == "receipt" and current and _named_in(job["company"], text):
            matches.append(Correlation(receipt_for=job["id"]))
    if kind == "rejection" and companies and roles and len(attempted) == 1 and attempted[0].current:
        return attempted[0]
    return matches[0] if len(matches) == 1 else Correlation()


def match(message: dict, jobs: list[dict]) -> str | None:
    result = correlate(message, jobs)
    return result.job_id if result.current else None


def _posting_url(url: str, sender_domain: str) -> str | None:
    url = url.rstrip(".,;:!?)")
    if "\\" in url or re.search(r"%0[0-9a-f]|%1[0-9a-f]|%2f|%5c|%7f", url, re.I):
        return None
    try:
        parts = urlsplit(url)
        domain = parts.hostname or ""
        if (
            parts.scheme != "https"
            or parts.netloc.lower() != domain
            or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z][a-z0-9-]*", domain)
            or domain.endswith((".local", ".localhost", ".internal"))
        ):
            return None
    except ValueError:
        return None
    if not (
        _within(domain, sender_domain)
        or any(_within(sender_domain, board) and _within(domain, board) for board in _BOARD_DOMAINS)
    ):
        return None
    path = parts.path.rstrip("/")
    if re.search(
        r"(?:^|/)(?:redirect|redirects|out|track|tracking|unsubscribe|login|click)(?:/|$)", path, re.I
    ):
        return None
    query = ""
    if _within(domain, "indeed.com") and path == "/viewjob":
        key = parse_qs(parts.query).get("jk", [])
        if len(key) != 1 or not re.fullmatch(r"[a-z0-9]{8,32}", key[0], re.I):
            return None
        query = f"jk={key[0]}"
    elif not re.search(
        r"/(?:jobs?(?:/view)?|positions?|opportunities|postings?|openings)/[^/]+", path, re.I
    ):
        return None
    return urlunsplit(("https", domain, path, query, ""))


def alert_links(message: dict) -> list[str]:
    if message.get("sender_verified") is not True or classify(message) != "alert":
        return []
    sender_domain = _domain(message.get("sender", ""))
    _, body = _text(message)
    candidates = [*_URL.findall(body), *message.get("links", [])]
    links = (_posting_url(url, sender_domain) for url in candidates)
    return list(dict.fromkeys(link for link in links if link))[:30]


def verification_code(
    message: dict,
    *,
    issuer: str,
    recipient: str,
    employer: str,
    attempted_at: int,
    now: int,
    max_age_seconds: int = 900,
) -> str | None:
    received = message.get("received_at")
    expected_address = address(issuer)
    expected_domain = issuer.strip().lower() if not expected_address else ""
    sender = address(message.get("sender", ""))
    expected_recipient = address(recipient)
    if (
        not expected_recipient
        or not sender
        or message.get("sender_verified") is not True
        or expected_recipient != address(message.get("recipient", ""))
        or ("delivered_to" in message and expected_recipient != address(message["delivered_to"]))
        or (sender != expected_address if expected_address else _domain(sender) != expected_domain)
        or type(received) is not int
        or type(now) is not int
        or type(attempted_at) is not int
        or type(max_age_seconds) is not int
        or not 0 < max_age_seconds <= 900
        or not attempted_at <= received <= now <= attempted_at + max_age_seconds
    ):
        return None
    subject, body = _text(message)
    if not _named_in(employer, subject + "\n" + body) or not contains_verification(subject, body):
        return None
    candidates = set()
    lines = (subject + "\n" + body).splitlines()
    for index, line in enumerate(lines):
        if not (_VERIFICATION.search(line) or _CODE_CONTEXT.search(line)):
            continue
        found = _CODE.findall(line)
        if not found:
            following = next((item.strip() for item in lines[index + 1 : index + 4] if item.strip()), "")
            found = [following] if _CODE.fullmatch(following) else []
        candidates.update(found)
    return next(iter(candidates)) if len(candidates) == 1 else None
