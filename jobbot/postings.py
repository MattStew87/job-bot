from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qs, parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit

UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
GREENHOUSE = {
    "boards.greenhouse.io",
    "job-boards.greenhouse.io",
    "boards-api.greenhouse.io",
    "boards.eu.greenhouse.io",
    "job-boards.eu.greenhouse.io",
    "boards-api.eu.greenhouse.io",
}
LEVER = {"jobs.lever.co", "jobs.eu.lever.co", "api.lever.co", "api.eu.lever.co"}
ASHBY = {"jobs.ashbyhq.com", "api.ashbyhq.com"}
INDEED = re.compile(r"(?:[a-z]+\.)?indeed\.(?:com|co\.uk|ca|com\.au|de|fr|nl|ie)")
HANDSHAKE = re.compile(r"(?:[a-z0-9-]+\.)?joinhandshake\.com")
BOARD = re.compile(r"[A-Za-z0-9_-]{1,150}")
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")
TRACKING = {
    "fbclid",
    "gclid",
    "msclkid",
    "gh_src",
    "lever-source",
    "ref",
    "referrer",
    "trackingid",
    "trk",
    "trkemail",
    "lipi",
    "li_fat_id",
    "src",
    "source",
    "from",
    "vjs",
    "attributionid",
}
CREDENTIAL = re.compile(
    r"(?:access[_-]?token|refresh[_-]?token|api[_-]?key|authorization|auth[_-]?token|password|session[_-]?id|x-amz-.*)",
    re.I,
)
SHARED = {
    "career",
    "careers",
    "job",
    "jobs",
    "opportunities",
    "openings",
    "positions",
    "search",
    "view",
    "apply",
    "apply-now",
    "application",
    "application-form",
    "embed",
    "job_app",
    "candidate",
    "career-site",
    "careersection",
}
_ACCOUNT_PATH = re.compile(
    r"/(?:email-preferences|unsubscribe|login|sign-in|signin|register|reset-password)(?:[/.]|$)", re.I
)


def _browser_path(path: str) -> str:
    def unreserved(match):
        char = chr(int(match[1], 16))
        return char if char.isascii() and (char.isalnum() or char in "-._~") else match[0].upper()

    path = re.sub(r"%([a-fA-F0-9]{2})", unreserved, path)
    segments = []
    for segment in path.split("/")[1:]:
        if segment == "..":
            if segments:
                segments.pop()
        elif segment != ".":
            segments.append(segment)
    if path.endswith(("/.", "/..")):
        segments.append("")
    return "/" + "/".join(segments)


def public_url(value: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 8192:
        raise ValueError("Expected a public HTTPS URL")
    if re.search(r"[\x00-\x20\x7f\\]", value):
        raise ValueError("Invalid URL characters")
    parts = urlsplit(value)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.port not in (None, 443)
    ):
        raise ValueError("Expected public HTTPS on port 443 without credentials")
    path = _browser_path(parts.path)
    if _ACCOUNT_PATH.search(path) or re.search(r"%(?:2f|5c|0[0-9a-f]|1[0-9a-f]|7f)", path, re.I):
        raise ValueError("The URL points to an account action")
    host = parts.hostname.rstrip(".").encode("idna").decode("ascii").lower()
    if (
        "." not in host
        or len(host) > 253
        or any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in host.split(".")
        )
    ):
        raise ValueError("Expected a public DNS hostname")
    if host.endswith((".localhost", ".local", ".internal", ".home.arpa", ".onion")) or not re.search(
        r"[a-z]", host.rsplit(".", 1)[-1]
    ):
        raise ValueError("Expected a public DNS hostname")
    pairs = parse_qsl(parts.query, keep_blank_values=True, max_num_fields=128)
    if any(
        CREDENTIAL.fullmatch(key)
        or key.casefold() == "token"
        and not (
            host in GREENHOUSE
            and path.rstrip("/") == "/embed/job_app"
            and re.fullmatch(r"[0-9]{1,20}", val)
        )
        for key, val in pairs
    ):
        raise ValueError("Credentials are not supported in reader URLs")
    return urlunsplit(
        (
            "https",
            host,
            quote(path, safe="/%:@!$&'()*+,;=-._~"),
            quote(parts.query, safe="/%?:@!$&'()*+,;=-._~"),
            "",
        )
    )


def canonical_url(url: str) -> str:
    parts = urlsplit(public_url(url))
    host = parts.hostname or ""
    path = parts.path.rstrip("/") or "/"
    pairs = [
        (key, val)
        for key, val in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in TRACKING and not key.lower().startswith("utm_")
    ]
    if re.fullmatch(r"(?:(?:www|[a-z]{2})\.)?linkedin\.com", host):
        match = re.fullmatch(r"/(?:comm/)?jobs/view/(?:[^/]+-)?(\d+)", path)
        if match:
            return f"https://www.linkedin.com/jobs/view/{match[1]}"
    if INDEED.fullmatch(host) and path in {"/viewjob", "/rc/clk", "/pagead/clk"}:
        values = parse_qs(parts.query).get("jk", [])
        if len(values) == 1 and re.fullmatch(r"[a-fA-F0-9]{16}", values[0]):
            return f"https://www.indeed.com/viewjob?jk={values[0].lower()}"
    if HANDSHAKE.fullmatch(host) and re.fullmatch(r"/(?:stu/)?jobs/\d+", path):
        return f"https://{host}/stu/jobs/{path.rsplit('/', 1)[-1]}"
    return urlunsplit(("https", host, path, urlencode(sorted(pairs, key=lambda pair: pair[0])), ""))


def ats_posting(url: str) -> tuple[str, str, str] | None:
    parts = urlsplit(url)
    host, path = parts.hostname, parts.path.rstrip("/")
    if host in GREENHOUSE:
        kind = "greenhouse_eu" if ".eu." in host else "greenhouse"
        if path in {"/embed/job_app", "/embed/job_board"}:
            query = parse_qs(parts.query)
            board, number = query.get("for", []), query.get("token", [])
            if (
                len(board) == len(number) == 1
                and BOARD.fullmatch(board[0])
                and number[0].isascii()
                and number[0].isdigit()
            ):
                return kind, board[0], number[0]
        match = re.fullmatch(r"/(?:v1/boards/)?([A-Za-z0-9_-]+)/(?:jobs|info)/(\d+)(?:/apply)?", path)
        if match:
            return kind, match[1], match[2]
    if host in ASHBY | LEVER:
        match = re.fullmatch(
            rf"/(?:v0/postings/|posting-api/job-board/)?([A-Za-z0-9_-]+)/({UUID})(?:/application|/apply)?",
            path,
        )
        if match:
            kind = "ashby" if host in ASHBY else ("lever_eu" if ".eu." in host else "lever")
            return kind, match[1], match[2].lower()
    return None


def _platform_key(url: str) -> str | None:
    if ats := ats_posting(url):
        kind, board, number = ats
        return f"{kind}:{board.lower()}:{number}"
    parts = urlsplit(url)
    host, path = parts.hostname or "", parts.path
    if host == "www.linkedin.com" and (match := re.fullmatch(r"/jobs/view/(\d+)", path)):
        return f"linkedin:{match[1]}"
    if (
        host == "www.indeed.com"
        and path == "/viewjob"
        and (match := re.fullmatch(r"jk=([a-f0-9]{16})", parts.query))
    ):
        return f"indeed:{match[1]}"
    if HANDSHAKE.fullmatch(host) and (match := re.fullmatch(r"/stu/jobs/(\d+)", path)):
        return f"handshake:{match[1]}"
    if host in {"wellfound.com", "www.wellfound.com", "angel.co"} and (
        match := re.fullmatch(r"/(?:company/[^/]+/)?jobs/(\d+)(?:-[^/]+)?", path)
    ):
        return f"wellfound:{match[1]}"
    if host.endswith(".oraclecloud.com") and (
        match := re.fullmatch(
            r"/hcmUI/CandidateExperience/[^/]+/sites/[^/]+/job/(T?\d+)(?:/apply)?", path
        )
    ):
        return f"oracle:{host}:{match[1]}"
    return None


def specific_link(url: str) -> bool:
    url = canonical_url(url)
    if _platform_key(url):
        return True
    parts = urlsplit(url)
    if parts.hostname in GREENHOUSE | LEVER | ASHBY:
        return False
    if any(
        re.fullmatch(r"(?:gh_jid|jk|job(?:_?id)?|req(?:uisition)?(?:_?id)?|posting_?id)", key, re.I)
        and ID.fullmatch(val)
        for key, val in parse_qsl(parts.query)
    ):
        return True
    path = [part.lower() for part in parts.path.strip("/").split("/") if part]
    if path and re.fullmatch(r"[a-z]{2}(?:-[a-z]{2})?", path[0]):
        path = path[1:]
    if not path or all(part in SHARED for part in path):
        return False
    end = path[-1]
    return end not in {"search", "apply", "apply-now", "application", "application-form"} or (
        len(path) >= 3 and path[-2] not in SHARED and any(char.isdigit() for char in path[-2])
    )


def identities(job: dict) -> list[str]:
    aliases: list[str] = []
    primary_key = None
    for field in ("url", "apply_url"):
        raw = job.get(field)
        if not raw:
            continue
        try:
            url = canonical_url(raw)
        except ValueError:
            continue
        if not specific_link(url):
            continue
        key = _platform_key(url)
        if field == "url":
            primary_key = key
        elif (
            primary_key
            and key
            and primary_key != key
            and not primary_key.startswith(("linkedin:", "indeed:", "wellfound:", "handshake:"))
        ):
            continue
        if key:
            aliases.append(key)
        aliases.append(f"url:{url}")
        if not key:
            parts = urlsplit(url)
            parent, _, action = parts.path.rpartition("/")
            if action.lower() in {"apply", "apply-now", "application", "application-form"} and any(
                c.isdigit() for c in parent.rsplit("/", 1)[-1]
            ):
                posting = parts._replace(path=parent).geturl()
                if specific_link(posting):
                    aliases.append(f"url:{posting}")
    req = job.get("requisition")
    if isinstance(req, str | int) and not isinstance(req, bool) and ID.fullmatch(str(req)):
        domain = job.get("employer_domain")
        company = job.get("company")
        if isinstance(domain, str) and domain:
            try:
                domain = (
                    urlsplit(public_url(f"https://{domain}")).hostname
                    if re.fullmatch(r"[\w.-]+", domain)
                    else None
                )
            except ValueError:
                domain = None
        else:
            domain = None
        if domain and not _employer_host(domain):
            domain = None
        scope = (
            domain.removeprefix("www.")
            if domain
            else " ".join(company.casefold().split())
            if isinstance(company, str)
            else ""
        )
        if scope and scope != "unknown":
            aliases.append(f"req:{scope}:{str(req).casefold()}")
    return list(dict.fromkeys(aliases))


def _employer_host(host: str) -> bool:
    return not (
        host in GREENHOUSE | LEVER | ASHBY
        or HANDSHAKE.fullmatch(host)
        or INDEED.fullmatch(host)
        or any(
            host == shared or host.endswith(f".{shared}")
            for shared in (
                "linkedin.com",
                "facebook.com",
                "wellfound.com",
                "instagram.com",
                "x.com",
                "oraclecloud.com",
            )
        )
    )


class Page(HTMLParser):
    def __init__(self, text: str):
        super().__init__(convert_charrefs=True)
        self.nodes: dict[str, list[tuple[dict, str]]] = {}
        self._active: dict[str, tuple[dict, list[str]]] = {}
        self._count = 0
        self.feed(text)
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in {"a", "script", "link", "select"}:
            return
        self._count += 1
        if self._count > 20_000:
            raise ValueError("The career page exceeded its markup limit")
        if tag == "link":
            self.nodes.setdefault(tag, []).append((dict(attrs), ""))
        else:
            self.handle_endtag(tag)
            self._active[tag] = (dict(attrs), [])

    def handle_endtag(self, tag: str) -> None:
        if entry := self._active.pop(tag, None):
            attrs, pieces = entry
            separator = "\n" if tag == "select" else " "
            self.nodes.setdefault(tag, []).append((attrs, separator.join(pieces).strip()))

    def handle_data(self, data: str) -> None:
        for _, pieces in self._active.values():
            pieces.append(data)

    def links(self) -> list[tuple[dict, str]]:
        return self.nodes.get("a", [])

    def job_nodes(self) -> list[dict]:
        pending = []
        for attrs, script in self.nodes.get("script", []):
            if (attrs.get("type") or "").split(";", 1)[0].strip().lower() == "application/ld+json":
                try:
                    pending.append(json.loads(script))
                except (ValueError, RecursionError):
                    continue
        jobs = []
        while pending:
            node = pending.pop()
            if isinstance(node, list):
                pending.extend(reversed(node))
            elif isinstance(node, dict):
                types = node.get("@type")
                types = types if isinstance(types, list) else [types]
                if any(text(item).rstrip("/").rsplit("/", 1)[-1] == "JobPosting" for item in types):
                    jobs.append(node)
                else:
                    pending.extend(
                        node[key]
                        for key in ("@graph", "itemListElement", "item", "mainEntity")
                        if key in node
                    )
        return jobs


class _PlainText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.pieces: list[str] = []
        self._hidden = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self._hidden = True
        elif tag in {"br", "p", "li", "div", "section", "h1", "h2", "h3", "h4", "tr"}:
            self.pieces.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self._hidden = False
        elif tag in {"p", "li", "div", "section", "h1", "h2", "h3", "h4", "tr"}:
            self.pieces.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.pieces.append(data)


def plain(value: object) -> str:
    if not isinstance(value, str):
        return ""
    parser = _PlainText()
    parser.feed(unescape(value) if "<" not in value and "&lt;" in value else value)
    parser.close()
    return "\n".join(
        line for line in (" ".join(line.split()) for line in "".join(parser.pieces).splitlines()) if line
    )


def text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def published(value: object) -> str:
    try:
        if (
            type(value) is int
            or isinstance(value, str)
            and value.isascii()
            and value.isdigit()
            and len(value) >= 9
        ):
            stamp = int(value)
            return datetime.fromtimestamp(stamp / 1000 if stamp >= 10**12 else stamp, UTC).isoformat()
        if isinstance(value, str) and value:
            try:
                return datetime.fromisoformat(value).isoformat()
            except ValueError:
                return parsedate_to_datetime(value).isoformat()
    except (ValueError, OverflowError, OSError):
        pass
    return ""


def arrangement(value: object) -> str:
    return {
        "remote": "remote",
        "telecommute": "remote",
        "hybrid": "hybrid",
        "onsite": "onsite",
        "on-site": "onsite",
        "on site": "onsite",
        "office": "onsite",
    }.get(text(value).casefold(), "unknown")


def annual_salary(currency: object, period: object, minimum: object, maximum: object) -> dict:
    if text(currency).upper() != "USD" or text(period).lower() not in {
        "annual",
        "annually",
        "year",
        "yearly",
        "per year",
    }:
        return {"salary_min": None, "salary_max": None}
    bounds = [
        int(val) if type(val) in {int, float} and 0 < val <= 100_000_000 else None
        for val in (minimum, maximum)
    ]
    if all(val is not None for val in bounds) and bounds[0] > bounds[1]:
        bounds = [None, None]
    return dict(zip(("salary_min", "salary_max"), bounds, strict=True))


def job_record(company: str, title: object, url: str, source: str, **fields: object) -> dict:
    company, title = text(company), text(title)
    url = canonical_url(url)
    if not company or not title or not specific_link(url):
        raise ValueError("Posting must identify an employer, title and specific job URL")
    publish_date = published(fields.get("posted_at"))
    fields.update(company=company, title=title, url=url, source=source)
    if publish_date:
        fields["posted_at"] = publish_date
    else:
        fields.pop("posted_at", None)
    apply = fields.get("apply_url")
    if apply:
        fields["apply_url"] = public_url(apply)
    else:
        fields.pop("apply_url", None)
    return fields


def _mapping(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def posting_data(
    node: dict, url: str, company: str, source: str, *, today: date | None = None, document_url: str = ""
) -> dict:
    employer_value = node.get("hiringOrganization")
    employer = _mapping(employer_value)
    company = text(employer.get("name")) or text(employer_value) or company
    locations = node.get("jobLocation")
    locations = locations if isinstance(locations, list) else [locations]
    labels = []
    for place in locations:
        address = _mapping(place).get("address", place)
        city, region, country = (
            _mapping(address).get(key) for key in ("addressLocality", "addressRegion", "addressCountry")
        )
        parts = (text(city), text(region), text(country) or text(_mapping(country).get("name")))
        labels.append(text(address) or ", ".join(filter(None, parts)))
    location = " · ".join(dict.fromkeys(filter(None, labels)))
    identifier = node.get("identifier")
    identifier = _mapping(identifier).get("value") if isinstance(identifier, dict) else identifier
    req = str(identifier) if type(identifier) in {int, str} and ID.fullmatch(str(identifier)) else ""
    salary = _mapping(node.get("baseSalary"))
    amount = _mapping(salary.get("value"))
    exact = amount.get("value", salary.get("value"))
    expiry = published(node.get("validThrough"))
    closed = bool(expiry and date.fromisoformat(expiry[:10]) < (today or datetime.now(UTC).date()))
    domain = ""
    for org_url in (text(employer.get("url")), text(employer.get("sameAs"))):
        if not org_url:
            continue
        try:
            host = urlsplit(public_url(org_url)).hostname or ""
        except ValueError:
            continue
        if _employer_host(host):
            domain = host
            break
    apply = linked_url(document_url or url, node.get("applicationUrl") or node.get("applyUrl"))
    return job_record(
        company,
        plain(node.get("title")),
        url,
        source,
        apply_url=apply if apply and specific_link(apply) else None,
        description=plain(node.get("description")),
        location=location,
        requisition=req,
        posted_at=node.get("datePosted"),
        employer_domain=domain,
        arrangement=arrangement(node.get("jobLocationType")),
        closed=closed,
        **annual_salary(
            salary.get("currency"),
            amount.get("unitText") or salary.get("unitText"),
            amount.get("minValue", exact),
            amount.get("maxValue", exact),
        ),
    )


def linked_url(base: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip() or re.search(r"[\x00-\x1f\x7f\\]", value):
        return ""
    try:
        return public_url(urljoin(base, value.strip()))
    except ValueError:
        return ""


def posting_from_page(url: str, page: Page, company: str, source: str) -> dict:
    canonical = canonical_url(url)
    nodes = page.job_nodes()
    exact = [
        node
        for node in nodes
        if (target := linked_url(url, node.get("url") or node.get("@id")))
        and canonical_url(target) == canonical
    ]
    if len(exact) == 1:
        node = exact[0]
    elif not exact and len(nodes) == 1 and not (text(nodes[0].get("url")) or text(nodes[0].get("@id"))):
        node = nodes[0]
    else:
        raise ValueError("Page has no unambiguous structured job posting")
    job = posting_data(node, canonical, company, source, document_url=url)
    if "apply_url" not in job:
        candidates = {
            link
            for attrs, label in page.links()
            if (link := linked_url(url, attrs.get("href")))
            and ats_posting(link)
            and (
                "btn-apply-job-external" in text(attrs.get("class")).split()
                or "apply" in text(attrs.get("rel")).split()
                or label.casefold()
                in {"apply", "apply now", "apply on employer site", "continue on ashby"}
            )
        }
        if len(candidates) == 1:
            job["apply_url"] = candidates.pop()
    return job
