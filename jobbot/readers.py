from __future__ import annotations

import json
import re
import socket
import ssl
import threading
import time
from collections.abc import Callable
from ipaddress import ip_address, ip_network
from pathlib import Path
from queue import Empty, Queue
from urllib.parse import urlencode, urljoin, urlsplit
from xml.etree import ElementTree

import urllib3

from .postings import (
    BOARD,
    ID,
    UUID,
    Page,
    annual_salary,
    arrangement,
    ats_posting,
    job_record,
    linked_url,
    plain,
    posting_data,
    posting_from_page,
    public_url,
    specific_link,
    text,
)
from .postings import canonical_url as canonical_url
from .postings import identities as identities

Reader = Callable[[str], str | bytes | tuple[str, str | bytes]]
MAX_BYTES = 32_000_000
MAX_SOURCE_BYTES = 128_000_000
MAX_REQUESTS = 320
MAX_SOURCE_SECONDS = 100
MAX_REQUEST_SECONDS = 15
MAX_REDIRECTS = 5
_FETCH_SLOTS = threading.BoundedSemaphore(12)
_UNSAFE_RANGES = tuple(
    ip_network(prefix)
    for prefix in (
        "192.0.0.0/24",
        "192.88.99.0/24",
        "64:ff9b::/96",
        "64:ff9b:1::/48",
        "2002::/16",
        "2001::/32",
        "3fff::/20",
    )
)


class MissingPosting(ValueError):
    """An external reference was absent from a complete employer board."""


class ReadError(ValueError):
    def __init__(self, message: str, *, status: int | None = None):
        super().__init__(message)
        self.status = status


def _resolve(host: str) -> list[str]:
    records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = list(dict.fromkeys(str(ip_address(record[4][0])) for record in records))
    if not addresses:
        raise ReadError("The reader found no public DNS addresses")
    for value in addresses:
        address = ip_address(value)
        if (
            not address.is_global
            or address.is_multicast
            or address.is_reserved
            or getattr(address, "scope_id", None)
            or getattr(address, "is_site_local", False)
            or any(address in network for network in _UNSAFE_RANGES)
        ):
            raise ReadError("The reader rejected a non-public DNS address")
    return addresses


def _network_read(url: str, deadline: float, endpoint: str) -> tuple[str, bytes]:
    for _ in range(MAX_REDIRECTS + 1):
        if time.monotonic() >= deadline:
            raise ReadError("The reader request timed out")
        parts = urlsplit(url)
        host = parts.hostname
        addresses = _resolve(host)
        for address in addresses:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ReadError("The reader request timed out")
            pool = urllib3.HTTPSConnectionPool(
                address,
                port=443,
                server_hostname=host,
                assert_hostname=host,
                ssl_context=ssl.create_default_context(),
                timeout=min(remaining, 5),
            )
            try:
                response = pool.urlopen(
                    "GET",
                    parts.path + (f"?{parts.query}" if parts.query else ""),
                    headers={
                        "Host": host,
                        "User-Agent": "JobBot public posting reader",
                        "Accept": "application/json, application/xml, text/xml, text/html, */*",
                        "Accept-Encoding": "identity",
                    },
                    preload_content=False,
                    redirect=False,
                    retries=False,
                )
            except (OSError, urllib3.exceptions.HTTPError):
                pool.close()
                continue
            try:
                if response.status in {301, 302, 303, 307, 308}:
                    location = response.get_redirect_location()
                    if not location or re.search(r"[\x00-\x20\x7f\\]", location):
                        raise ReadError("The redirect did not identify a destination")
                    url = public_url(urljoin(url, location))
                    if endpoint and canonical_url(url) != endpoint:
                        raise ReadError("The API redirected away from the expected endpoint")
                    break
                if response.status != 200:
                    raise ReadError(
                        f"The public reader received HTTP {response.status}", status=response.status
                    )
                if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise ReadError("The reader received an unsupported content encoding")
                length = response.headers.get("Content-Length")
                if length and (
                    not length.isascii()
                    or not length.isdigit()
                    or len(length) > 10
                    or int(length) > MAX_BYTES
                ):
                    raise ReadError("The reader response exceeds its size limit")
                if response.headers.get("Content-Range"):
                    raise ReadError("The reader received a partial response")
                output = bytearray()
                for chunk in response.stream(65_536, decode_content=False):
                    output.extend(chunk)
                    if len(output) > MAX_BYTES or time.monotonic() > deadline:
                        raise ReadError("The reader exhausted its response budget")
                return url, bytes(output)
            finally:
                response.close()
                pool.close()
        else:
            raise ReadError("The reader could not connect to the public server")
    raise ReadError("The reader exceeded its redirect limit")


def _bounded_read(url: str, deadline: float, endpoint: str) -> tuple[str, bytes]:
    if not _FETCH_SLOTS.acquire(blocking=False):
        raise ReadError("All public reader connections are busy")
    output: Queue = Queue(maxsize=1)

    def work() -> None:
        try:
            output.put(_network_read(url, deadline, endpoint))
        except Exception as error:
            output.put(error)
        finally:
            _FETCH_SLOTS.release()

    threading.Thread(target=work, daemon=True).start()
    try:
        result = output.get(timeout=max(0, deadline - time.monotonic()))
    except Empty:
        raise ReadError("The reader request timed out") from None
    if isinstance(result, ValueError):
        raise result
    if isinstance(result, Exception):
        raise ReadError("The public reader could not complete the request") from result
    return result


class _Session:
    def __init__(self, reader: Reader | None):
        self.reader = reader
        self.deadline = time.monotonic() + MAX_SOURCE_SECONDS
        self.remaining = MAX_REQUESTS
        self.remaining_bytes = MAX_SOURCE_BYTES
        self.board_cache: dict[tuple[str, str, str], list[dict]] = {}

    def read(self, url: str, *, same_endpoint: bool = False) -> tuple[str, bytes]:
        url = public_url(url)
        endpoint = canonical_url(url) if same_endpoint else ""
        now = time.monotonic()
        if self.remaining <= 0 or now >= self.deadline:
            raise ReadError("The public source exhausted its request budget")
        self.remaining -= 1
        if self.reader is None:
            final, payload = _bounded_read(url, min(now + MAX_REQUEST_SECONDS, self.deadline), endpoint)
        else:
            result = self.reader(url)
            final, payload = result if isinstance(result, tuple) and len(result) == 2 else (url, result)
        final = public_url(final)
        if endpoint and canonical_url(final) != endpoint:
            raise ReadError("The API redirected away from the expected endpoint")
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        if not isinstance(payload, bytes) or len(payload) > MAX_BYTES:
            raise ReadError("The reader received an invalid or oversized response")
        self.remaining_bytes -= len(payload)
        if self.remaining_bytes < 0:
            raise ReadError("The public source exhausted its response size budget")
        if time.monotonic() > self.deadline:
            raise ReadError("The public source exhausted its deadline")
        return final, payload

    def json(self, url: str) -> object:
        _, payload = self.read(url, same_endpoint=True)
        try:
            return json.loads(payload)
        except (ValueError, RecursionError):
            raise ValueError("The source returned invalid JSON") from None


def _object(value: object) -> dict:
    if not isinstance(value, dict):
        raise ValueError("The source did not return a JSON object")
    return value


def _rows(value: object) -> list[dict]:
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise ValueError("The source did not return an array of posting records")
    return value


def _optional(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _count(value: object, actual: int) -> None:
    if value is not None and (type(value) is not int or value != actual):
        raise ValueError("The source job count does not match its postings")


def _identifier(value: object, pattern: str) -> str:
    if type(value) not in {str, int} or not re.fullmatch(pattern, str(value)):
        raise ValueError("The source returned an invalid posting ID")
    return str(value)


_ATS = {"greenhouse", "greenhouse_eu", "ashby", "lever", "lever_eu"}


def _ats(session: _Session, kind: str, board: str, company: str) -> list[dict]:
    if not BOARD.fullmatch(board):
        raise ValueError("Invalid ATS board name")
    cache_key = kind, board, company
    if cache_key in session.board_cache:
        return session.board_cache[cache_key]
    source = f"{kind}:{board}"
    if kind.startswith("greenhouse"):
        region = ".eu" if kind.endswith("_eu") else ""
        data = _object(
            session.json(f"https://boards-api{region}.greenhouse.io/v1/boards/{board}/jobs?content=true")
        )
        records = _rows(data.get("jobs"))
        _count(_optional(data.get("meta")).get("total"), len(records))
    elif kind == "ashby":
        data = _object(
            session.json(
                f"https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true"
            )
        )
        records = _rows(data.get("jobs"))
    else:
        region = ".eu" if kind.endswith("_eu") else ""
        records = []
        for page in range(25):
            batch = _rows(
                session.json(
                    f"https://api{region}.lever.co/v0/postings/{board}?mode=json&limit=100&skip={page * 100}"
                )
            )
            if len(batch) > 100:
                raise ValueError("The Lever page exceeded its requested size")
            records.extend(batch)
            if len(batch) < 100:
                break
        else:
            raise ValueError("The Lever board exceeded its page limit")
    jobs, seen = [], set()
    for row in records:
        if kind.startswith("greenhouse"):
            number = _identifier(row.get("id"), r"[0-9]{1,20}")
            req = row.get("requisition_id")
            req = str(req) if type(req) in {int, str} and ID.fullmatch(str(req)) else ""
            redirect = ats_posting(canonical_url(row.get("absolute_url")))
            if redirect and (
                redirect[0] != kind
                or redirect[1].casefold() != board.casefold()
                or redirect[2] != number
            ):
                raise ValueError("Greenhouse returned a different posting URL")
            job = job_record(
                company,
                row.get("title"),
                row.get("absolute_url"),
                source,
                apply_url=f"https://job-boards{region}.greenhouse.io/embed/job_app?for={board}&token={number}",
                requisition=req,
                description=plain(row.get("content")),
                location=text(_optional(row.get("location")).get("name")),
                posted_at=row.get("first_published") or row.get("published_at"),
            )
        elif kind == "ashby":
            if row.get("isListed") is False:
                continue
            parsed = ats_posting(canonical_url(row.get("jobUrl")))
            if not parsed or parsed[0] != kind or parsed[1].casefold() != board.casefold():
                raise ValueError("Ashby returned an out-of-board posting")
            number = parsed[2]
            apply = row.get("applyUrl")
            if apply and ats_posting(canonical_url(apply)) != parsed:
                raise ValueError("Ashby returned a mismatched application link")
            compensation = _optional(row.get("compensation"))
            secondary = _rows(row.get("secondaryLocations") or [])
            locations = [text(row.get("location")), *(text(item.get("location")) for item in secondary)]
            job = job_record(
                company,
                row.get("title"),
                row["jobUrl"],
                source,
                apply_url=apply,
                description="\n".join(
                    filter(
                        None,
                        [
                            text(row.get("descriptionPlain")) or plain(row.get("descriptionHtml")),
                            text(
                                compensation.get("compensationTierSummary")
                                or compensation.get("scrapeableCompensationSalarySummary")
                            ),
                        ],
                    )
                ),
                location=" · ".join(dict.fromkeys(filter(None, locations))),
                arrangement=arrangement(row.get("workplaceType")),
                posted_at=row.get("publishedAt"),
            )
        else:
            number = _identifier(row.get("id"), UUID).lower()
            for field in ("hostedUrl", "applyUrl"):
                if field == "applyUrl" and not row.get(field):
                    continue
                parsed = ats_posting(canonical_url(row.get(field)))
                if (
                    not parsed
                    or parsed[0] != kind
                    or parsed[1].casefold() != board.casefold()
                    or parsed[2] != number
                ):
                    raise ValueError("Lever returned an out-of-board posting")
            sections = _rows(row.get("lists", []))
            salary = _optional(row.get("salaryRange"))
            categories = _optional(row.get("categories"))
            locations = [text(categories.get("location"))]
            if isinstance(categories.get("allLocations"), list):
                locations.extend(map(text, categories["allLocations"]))
            job = job_record(
                company,
                row.get("text"),
                row["hostedUrl"],
                source,
                apply_url=row.get("applyUrl"),
                description="\n".join(
                    filter(
                        None,
                        [
                            text(row.get("descriptionPlain")) or plain(row.get("description")),
                            *(
                                "\n".join(
                                    filter(None, (text(item.get("text")), plain(item.get("content"))))
                                )
                                for item in sections
                            ),
                            text(row.get("additionalPlain")) or plain(row.get("additional")),
                        ],
                    )
                ),
                location=" · ".join(dict.fromkeys(filter(None, locations))),
                arrangement=arrangement(row.get("workplaceType")),
                posted_at=row.get("publishedAt") or row.get("postedAt"),
                **annual_salary(
                    salary.get("currency"), salary.get("interval"), salary.get("min"), salary.get("max")
                ),
            )
        if number in seen:
            raise ValueError("The ATS source returned duplicate posting IDs")
        seen.add(number)
        jobs.append(job)
    session.board_cache[cache_key] = jobs
    return jobs


def _remotive(session: _Session, category: str) -> list[dict]:
    if not BOARD.fullmatch(category):
        raise ValueError("Invalid Remotive category")
    data = _object(session.json(f"https://remotive.com/api/remote-jobs?category={category}"))
    rows = _rows(data.get("jobs"))
    _count(data.get("job-count", data.get("job_count")), len(rows))
    jobs = []
    for row in rows:
        jobs.append(
            job_record(
                text(row.get("company_name")),
                row.get("title"),
                row.get("url"),
                f"remotive:{category}",
                description="\n".join(
                    filter(None, (plain(row.get("description")), text(row.get("salary"))))
                ),
                location=text(row.get("candidate_required_location")),
                arrangement="remote",
                posted_at=row.get("publication_date"),
            )
        )
    if len({job["url"] for job in jobs}) != len(jobs):
        raise ValueError("Remotive returned repeated posting URLs")
    return jobs


def _rss(session: _Session, locator: str, name: str) -> list[dict]:
    final, payload = session.read(locator)
    try:
        xml = payload.decode("utf-8-sig")
        if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", xml, re.I):
            raise ValueError("The reader rejects XML document types and entities")
        root = ElementTree.fromstring(xml)
    except (UnicodeError, ElementTree.ParseError):
        raise ValueError("The reader received an invalid UTF-8 job feed") from None
    format_name = root.tag.rsplit("}", 1)[-1].lower()
    if format_name not in {"rss", "feed", "rdf"}:
        raise ValueError("The document is not an RSS or Atom feed")
    jobs = []
    for item in root.iter():
        if item.tag.rsplit("}", 1)[-1] not in {"entry", "item"}:
            continue
        fields = {}
        for child in item:
            key = child.tag.rsplit("}", 1)[-1].lower()
            if key == "link" and child.get("rel", "alternate") != "alternate":
                continue
            fields[key] = text(child.get("href")) or text("".join(child.itertext()))
        url = linked_url(final, fields.get("link"))
        jobs.append(
            job_record(
                fields.get("company") or fields.get("companyname") or name,
                fields.get("title"),
                url,
                f"rss:{locator}",
                description=plain(
                    fields.get("encoded")
                    or fields.get("description")
                    or fields.get("summary")
                    or fields.get("content")
                ),
                location=fields.get("location", ""),
                posted_at=fields.get("pubdate") or fields.get("published") or fields.get("date"),
            )
        )
    return _distinct(jobs)


def _distinct(jobs: list[dict]) -> list[dict]:
    distinct = {}
    for job in jobs:
        distinct.setdefault(job["url"], job)
    return list(distinct.values())


_JOB_PATH = re.compile(
    r"/(?:positions?|careers?|jobs?|job-openings|openings|job-detail|job-details)/[^/]+", re.I
)
_SELECTOR = re.compile(r"a(?:([.#])([A-Za-z0-9_-]+))?(?:\[([a-zA-Z][\w-]*)(?:=([A-Za-z0-9_.-]+))?\])?")
_CAREER_NAV = re.compile(
    r"/(?:about|benefits|culture|faq|how-to-apply|join-us|locations|students|teams)(?:/|$)", re.I
)


def career_selector(selector: str) -> re.Match[str] | None:
    selection = _SELECTOR.fullmatch(selector) if selector else None
    if selector and not selection:
        raise ValueError("Career selectors support a single anchor class, ID or attribute")
    return selection


def _career_links(page: Page, base: str, selector: str = "") -> list[str]:
    selection = career_selector(selector)
    links = []
    for attrs, label in page.links():
        url = linked_url(base, attrs.get("href"))
        if (
            not label
            or not url
            or not specific_link(url)
            or "next" in (attrs.get("rel") or "").lower().split()
        ):
            continue
        target = urlsplit(url)
        ats = ats_posting(url)
        if target.hostname != urlsplit(base).hostname and not ats:
            continue
        if selection:
            marker, tag, attribute, value = selection.groups()
            if (
                marker == "."
                and tag not in (attrs.get("class") or "").split()
                or marker == "#"
                and attrs.get("id") != tag
            ):
                continue
            if attribute and (attribute not in attrs or value is not None and attrs[attribute] != value):
                continue
        elif not ats and (not _JOB_PATH.search(target.path) or _CAREER_NAV.search(target.path)):
            continue
        links.append(url)
    return links


def _careers(session: _Session, locator: str, name: str, source: dict) -> list[dict]:
    locator = public_url(locator)
    provenance = f"careers:{locator}"
    selector = source.get("link_selector", "")
    if not isinstance(selector, str):
        raise ValueError("The career link selector must be text")
    limit = source.get("max_postings", 60)
    if type(limit) is not int or not 1 <= limit <= 120:
        raise ValueError("The career page exceeded its posting limit")
    requested = locator
    pages = set()
    jobs = {}
    links = {}
    for _ in range(10):
        final, payload = session.read(requested, same_endpoint=bool(pages))
        page = _html(payload)
        index = canonical_url(final)
        if index in pages:
            raise ValueError("The career listing repeated a page")
        pages.add(index)
        for node in page.job_nodes():
            url = linked_url(final, node.get("url") or node.get("@id"))
            if not url or not specific_link(url):
                continue
            if urlsplit(url).hostname == urlsplit(final).hostname or ats_posting(url):
                job = posting_data(node, url, name, provenance, document_url=final)
                jobs.setdefault(job["url"], job)
        for url in _career_links(page, final, selector):
            links.setdefault(canonical_url(url), url)
        if len(jobs.keys() | links.keys()) > limit:
            raise ValueError("The career page exceeded its posting limit")
        next_pages = {}
        for attrs, _ in page.nodes.get("link", []) + page.links():
            if "next" not in (attrs.get("rel") or "").lower().split():
                continue
            url = linked_url(final, attrs.get("href"))
            if not url or urlsplit(url).hostname != urlsplit(final).hostname:
                raise ValueError("The career listing supplied an out-of-scope next page")
            next_pages[canonical_url(url)] = url
        if not next_pages:
            break
        if len(next_pages) != 1 or pages.intersection(next_pages):
            raise ValueError("The career listing supplied ambiguous pagination")
        requested = next(iter(next_pages.values()))
    else:
        raise ValueError("The career listing exceeded its page limit")
    for key, link in links.items():
        if key not in jobs:
            job = _import_posting(session, link, name)
            jobs.setdefault(job["url"], {**job, "source": provenance})
    if not jobs:
        raise ValueError("The career page did not expose readable job postings")
    return list(jobs.values())


def _html(payload: bytes) -> Page:
    try:
        return Page(payload.decode("utf-8-sig"))
    except UnicodeError:
        raise ValueError("The reader received an invalid UTF-8 career page") from None


def _import_posting(session: _Session, url: str, company: str) -> dict:
    from . import saic

    requested = public_url(url)
    url = canonical_url(requested)
    if not specific_link(url):
        raise ValueError("Use a specific job posting URL")
    if (number := saic.job_number(url)) is not None:
        return saic.details(session.json, [number])[0]
    if ats := ats_posting(url):
        kind, board, number = ats
        if kind.startswith("greenhouse"):
            region = ".eu" if kind.endswith("_eu") else ""
            endpoint = f"https://boards-api{region}.greenhouse.io/v1/boards/{board}/jobs/{number}"
            row = _object(session.json(endpoint))
            if _identifier(row.get("id"), r"[0-9]{1,20}") != number:
                raise ValueError("Greenhouse returned a different posting")
            title = company or text(row.get("company_name")) or board
            redirect = ats_posting(canonical_url(row.get("absolute_url") or url))
            if redirect and (
                redirect[0] != kind
                or redirect[1].casefold() != board.casefold()
                or redirect[2] != number
            ):
                raise ValueError("Greenhouse returned a different posting URL")
            req = row.get("requisition_id")
            return job_record(
                title,
                row.get("title"),
                row.get("absolute_url") or url,
                f"{kind}:{board}",
                apply_url=f"https://job-boards{region}.greenhouse.io/embed/job_app?for={board}&token={number}",
                requisition=str(req) if type(req) in {int, str} and ID.fullmatch(str(req)) else "",
                description=plain(row.get("content")),
                location=text(_optional(row.get("location")).get("name")),
                posted_at=row.get("first_published") or row.get("published_at"),
            )
        key = f"{kind}:{board.lower()}:{number}"
        for job in _ats(session, kind, board, company or board):
            if key in identities(job):
                return job
        raise MissingPosting("The referenced posting was absent from the complete employer board")
    final, payload = session.read(requested)
    initial_platform = [key for key in identities({"url": url}) if not key.startswith("url:")]
    if initial_platform and not set(initial_platform).intersection(identities({"url": final})):
        raise ValueError("The source redirected to a different posting")
    job = posting_from_page(final, _html(payload), company, f"posting:{url}")
    if saic.is_posting(url) or saic.is_posting(final):
        job.update(saic.manual_fields(job["description"]))
        job["employer_domain"] = "saic.com"
        if not job.get("requisition") and (req := saic.requisition(job)):
            job["requisition"] = req
    return job


def import_posting(url: str, *, reader: Reader | None = None, company: str = "") -> dict:
    """Read one employer or board posting without application or browser actions."""
    return _import_posting(_Session(reader), url, text(company))


def _hiring_thread(session: _Session, locator: str) -> list[dict]:
    api = "https://hn.algolia.com/api/v1/"
    if locator == "whoishiring":
        params = urlencode(
            {"tags": "story,author_whoishiring", "query": "Ask HN: Who is hiring?", "hitsPerPage": 12}
        )
        hits = _rows(_object(session.json(f"{api}search_by_date?{params}")).get("hits"))
        thread = next(
            (
                hit
                for hit in hits
                if text(hit.get("title")).startswith("Ask HN: Who is hiring?")
                and hit.get("author") == "whoishiring"
            ),
            None,
        )
        if thread is None:
            raise ValueError("The source did not expose a Who Is Hiring thread")
        locator = str(thread.get("objectID", ""))
    number = _identifier(locator, r"[0-9]{1,20}")
    thread = _object(session.json(f"{api}items/{number}"))
    if (
        str(thread.get("id")) != number
        or thread.get("author") != "whoishiring"
        or not text(thread.get("title")).startswith("Ask HN: Who is hiring?")
    ):
        raise ValueError("The source is not a verified Who Is Hiring thread")
    links: dict[str, None] = {}
    for node in _rows(thread.get("children")):
        if node.get("deleted") or node.get("dead") or not (body := text(node.get("text"))):
            continue
        header = plain(body).split("\n", 1)[0]
        if re.search(r"\b(?:not hiring|positions? (?:are )?filled|no longer hiring)\b", header, re.I):
            continue
        for attrs, _ in Page(body).links():
            url = linked_url("https://news.ycombinator.com/", attrs.get("href"))
            if url and ats_posting(url):
                links[canonical_url(url)] = None
    if len(links) > 120:
        raise ValueError("The hiring thread exceeded its posting limit")
    jobs = []
    for link in links:
        try:
            job = _import_posting(session, link, "")
        except MissingPosting:
            continue
        except ReadError as exc:
            if exc.status in {404, 410}:
                continue
            raise
        jobs.append({**job, "source": f"hn:{number}"})
    return _distinct(jobs)


def load_catalog() -> list[dict]:
    return _rows(json.loads(Path(__file__).with_name("catalog.json").read_text(encoding="utf-8-sig")))


def fetch_source(source: dict, *, reader: Reader | None = None) -> list[dict]:
    """Return a complete scan of one configured public source or raise ValueError."""
    from . import saic

    source = _object(source)
    kind, name = text(source.get("kind")), text(source.get("name"))
    locator = source.get("locator")
    enabled = source.get("enabled", True)
    if type(enabled) is not bool or not kind or not name or not isinstance(locator, str) or not locator:
        raise ValueError("A source needs kind, name, locator and a boolean enabled setting")
    if not enabled:
        return []
    session = _Session(reader)
    if kind in _ATS:
        return _ats(session, kind, locator, name)
    if kind == "remotive":
        return _remotive(session, locator)
    if kind == "rss":
        return _rss(session, locator, name)
    if kind in {"hn", "hacker_news"}:
        return _hiring_thread(session, locator)
    if kind == "saic" or kind == "careers" and saic.is_board(locator):
        if locator.casefold() != "saic" and not saic.is_board(locator):
            raise ValueError("Use the SAIC public board locator")
        return saic.scan(session.json)
    if kind == "careers":
        return _careers(session, locator, name, source)
    if kind in {"posting", "employer_posting"}:
        return [_import_posting(session, locator, name)]
    raise ValueError("Unsupported public source type")
