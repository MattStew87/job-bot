import re
from email.utils import parseaddr
from urllib.parse import parse_qs, urlsplit, urlunsplit

_ADDRESS = re.compile(
    r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+",
    re.ASCII | re.I,
)
_ATS_DOMAINS = ("greenhouse-mail.io", "ashbyhq.com", "lever.co", "myworkday.com", "smartrecruiters.com")
_BOARD_DOMAINS = ("wellfound.com", "joinhandshake.com", "linkedin.com", "indeed.com")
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
_HYPOTHETICAL = re.compile(r"\b(?:if|may|might|could|should you|in the event)\b", re.I)
_DENIED = re.compile(
    r"\b(?:not|never|cannot|unable|no longer|\w+n['’]t)\s+(?:[\w'-]+\s+){0,4}"
    r"(?:receiv(?:e|ed) your application|offer you (?:the (?:position|role)|employment|a (?:job|position))|"
    r"job offer|offer (?:letter|of employment)|(?:schedule|arrange|confirm) (?:an? )?interview)\b|"
    r"\bapplication (?:was |has |is )?(?:not|never|hasn['’]t|wasn['’]t) "
    r"(?:yet |been |successfully |actually ){0,3}(?:received|submitted)\b|"
    r"\b(?:application (?:is |remains |was )?(?:incomplete|unfinished)|(?:finish|complete) (?:your|the) application)\b|"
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
            r"(?:have )?decided not to (?:move forward|proceed|continue)|"
            r"we (?:will not|won['’]t|are unable to) (?:be )?(?:mov\w+ forward|proceed\w*|continu\w*)|"
            r"(?:move|moved|moving|proceed|proceeded|proceeding) (?:ahead |forward )?with "
            r"(?:another|other|different) candidate|(?:were|have been) not selected|"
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
            r"\b(?:interview invitation|invitation to interview|interview (?:confirmed|scheduled)|"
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
_RECRUITER = re.compile(
    r"\b(?:recruiter|recruiting|talent acquisition|job opportunit(?:y|ies)|"
    r"your (?:background|experience) caught my (?:eye|attention)|"
    r"(?:interested in|open to) (?:a |an )?(?:new )?(?:role|position|opportunity))\b",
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
    r"\s+(?:at|with)\s+([^\n;!?]{2,120}?)(?=\s*[,!.;?]|\s*$)",
    re.I,
)
_ROLE_ONLY = re.compile(
    r"\b(?:application for|thank(?:s| you) for applying (?:for|to)|interview for)\s+(?:the |our )?"
    r"([^\n:;!?]{2,120}?)\s+(?:position|role|opening)(?=\s*[,!.;?]|\s*$)",
    re.I,
)
_BARE_ROLE = re.compile(
    r"\b(?:application for|thank(?:s| you) for applying for|interview for)\s+(?:the |our )?"
    r"([^\n:;!?]{2,120}?)(?:\s+(?:position|role|opening))?(?=\s*[,!.;?]|\s*$)",
    re.I | re.M,
)
_ROLE_LINE = re.compile(
    r"^\s*(?:job title|role|position|application (?:received|submitted|confirmation)|"
    r"interview invitation|assessment invitation)\s*[:\-–—]\s*(.{2,120})\s*$",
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


def opts_out(message: dict) -> bool:
    subject, body = _text(message)
    return bool(_OPT_OUT.search(body) or _OPT_OUT.fullmatch(subject))


def possible_update(message: dict) -> bool:
    subject, body = _text(message)
    text = subject + "\n" + body
    return bool(_DENIED.search(text) or any(pattern.search(text) for _, pattern in _OUTCOMES))


def classify(message: dict) -> str:
    subject, body = _text(message)
    if message.get("verification") is True or contains_verification(subject, body):
        return "verification"
    if re.match(r"^(?:re|fwd?)\s*:", subject, re.I):
        subject = ""
    if _ALERT.search(subject):
        return "alert"
    if _DENIED.search(subject + "\n" + body):
        return "other"
    sentences = re.split(r"(?<=[.!?])\s+|\n", body)
    direct = subject + "\n" + "\n".join(line for line in sentences if not _HYPOTHETICAL.search(line))
    outcomes = [category for category, pattern in _OUTCOMES if pattern.search(direct)]
    if "rejection" in outcomes and any(
        kind in outcomes for kind in ("offer", "interview", "assessment")
    ):
        return "other"
    if outcomes:
        return outcomes[0]
    text = subject + "\n" + body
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


def match(message: dict, jobs: list[dict]) -> str | None:
    sender_domain = _domain(message.get("sender", ""))
    if message.get("sender_verified") is not True or not sender_domain:
        return None
    if classify(message) in {"alert", "other", "verification"}:
        return None
    received_at = message.get("received_at")
    if type(received_at) is not int:
        return None

    subject, body = _text(message)
    text = subject + "\n" + body
    reqs = {match.rstrip(".").casefold() for match in _REQ.findall(text)}
    if message.get("requisition"):
        reqs.add(message["requisition"].strip().casefold())
    role_pairs = _ROLE.findall(text)
    companies = {_key(company) for _, company in role_pairs}
    roles = {_key(role) for role, _ in role_pairs} | {_key(role) for role in _ROLE_ONLY.findall(text)}
    roles |= {_key(role) for role in _BARE_ROLE.findall(_ROLE.sub("", text))}
    roles |= {_key(role) for role in _ROLE_LINE.findall(text)}
    if classify(message) == "recruiter" and not (reqs or roles):
        return None
    if len(reqs) > 1 or len(roles) > 1 or len(companies) > 1:
        return None

    thread = message.get("thread_id")
    linked = [job for job in jobs if thread and thread in job.get("thread_ids", [])]
    if len(linked) > 1:
        return None

    shared_ats = any(_within(sender_domain, domain) for domain in _ATS_DOMAINS)
    matches = []
    for job in linked or jobs:
        timeline = [job.get("attempted_at"), job.get("applied_at")]
        timestamps = [value for value in timeline if type(value) is int]
        if not timestamps or received_at < max(timestamps):
            continue
        company, title = job["company"], job["title"]
        if companies and _key(company) not in companies or roles and _key(title) not in roles:
            continue
        requisition = job.get("requisition") or ""
        if reqs and requisition.casefold() not in reqs:
            continue
        domain = job.get("employer_domain") or _host(job.get("url", ""))
        domain = domain.casefold().rstrip(".")
        shared_site = any(
            _within(domain, shared) for shared in (*_ATS_DOMAINS, *_BOARD_DOMAINS, "greenhouse.io")
        )
        employer_sender = not shared_site and _within(sender_domain, domain)
        if not employer_sender and not (shared_ats and (linked or _named_in(company, text))):
            continue
        if linked or roles or reqs:
            matches.append(job["id"])
    return matches[0] if len(matches) == 1 else None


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
        # A code may be placed on the next line of a multipart HTML template.
        found = _CODE.findall(line)
        if not found:
            following = next((item.strip() for item in lines[index + 1 : index + 4] if item.strip()), "")
            found = [following] if _CODE.fullmatch(following) else []
        candidates.update(found)
    return next(iter(candidates)) if len(candidates) == 1 else None
