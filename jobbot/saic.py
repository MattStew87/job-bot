from __future__ import annotations

import re
from collections.abc import Callable
from urllib.parse import urlencode, urlsplit

from .postings import arrangement, job_record, plain, public_url, text

HOST = "eihu.fa.us8.oraclecloud.com"
BOARD = f"https://{HOST}/hcmUI/CandidateExperience/en/sites/CX"
API = f"https://{HOST}/hcmRestApi/resources/latest/"
NUMBER = re.compile(r"T?[0-9]{1,20}")
LABEL = re.compile(
    r"\b(?:job\s*id|req(?:uisition)?(?:\s*(?:id|number|no\.?))?)\s*[:#-]?\s*(T?[0-9]{6,9})\b", re.I
)
DETAIL_LIMIT = 40
LISTING_LIMIT = 200
PAGE_LIMIT = 25
READ_LISTING = "recruitingCEJobRequisitions"
READ_DETAILS = "recruitingCEJobRequisitionDetails"
ReadJSON = Callable[[str], object]


class ListingChanged(ValueError):
    pass


def _parts(url: object) -> tuple[str, str]:
    try:
        parsed = urlsplit(public_url(url))
    except ValueError:
        return "", ""
    return parsed.hostname or "", parsed.path.rstrip("/")


def is_board(url: str) -> bool:
    host, path = _parts(url)
    if host == "jobs.saic.com":
        return path == "/search/jobs"
    return (
        host == HOST
        and re.fullmatch(r"/hcmUI/CandidateExperience/en/sites/CX(?:_1)?(?:/jobs)?", path) is not None
    )


def job_number(url: str) -> str | None:
    host, path = _parts(url)
    if host != HOST:
        return None
    match = re.fullmatch(
        rf"/hcmUI/CandidateExperience/en/sites/CX(?:_1)?/job/({NUMBER.pattern})(?:/apply)?", path
    )
    return match[1] if match else None


def is_posting(url: str) -> bool:
    host, path = _parts(url)
    return (
        job_number(url) is not None
        or host == "jobs.saic.com"
        and re.fullmatch(r"/jobs/\d+(?:-[^/]+)?", path) is not None
    )


def requisition(job: dict) -> str | None:
    for field in ("url", "apply_url"):
        if number := job_number(job.get(field, "")):
            return number
    scope = text(job.get("company")).casefold().strip(".")
    if not (
        scope in {"saic", "s.a.i.c", "science applications international corporation"}
        or any(is_posting(job.get(field, "")) for field in ("url", "apply_url"))
    ):
        return None
    explicit = job.get("requisition")
    if type(explicit) in {int, str} and NUMBER.fullmatch(str(explicit)):
        return str(explicit)
    for field in ("description", "title"):
        if match := LABEL.search(text(job.get(field))):
            return match[1].upper()
    return None


def manual_fields(description: str) -> dict:
    fields: dict = {"manual": True}
    minimum = re.search(r"^Minimum Clearance Required:[ \t]*(\S[^\n]*)$", description, re.I | re.M)
    obtain = re.search(
        r"^Clearance Level Must Be Able to Obtain:[ \t]*(\S[^\n]*)$", description, re.I | re.M
    )
    if minimum:
        fields["minimum_clearance"] = minimum[1].strip()
        fields["requires_clearance"] = fields["minimum_clearance"].casefold() not in {
            "none",
            "n/a",
            "not required",
        }
    if obtain:
        fields["clearance_to_obtain"] = obtain[1].strip()
    if re.search(
        r"\b(?:must (?:currently )?(?:possess|have|hold)|requires?) (?:an? )?(?:active|current) [^.\n]{0,60}clearance\b",
        description,
        re.I,
    ):
        fields["requires_clearance"] = True
    return fields


def _rows(value: object) -> list[dict]:
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise ValueError("Invalid SAIC posting records")
    return value


def posting(row: dict) -> dict:
    value = row.get("Id")
    number = str(value) if type(value) in {str, int} else ""
    parts = [
        row.get("ExternalDescriptionStr") or row.get("ShortDescriptionStr"),
        row.get("ExternalResponsibilitiesStr"),
        row.get("ExternalQualificationsStr"),
    ]
    description = "\n\n".join(dict.fromkeys(filter(None, map(plain, parts))))
    if not NUMBER.fullmatch(number) or not text(row.get("Title")) or not description:
        raise ValueError("SAIC returned an incomplete job posting")
    locations = [text(row.get("WorkplaceType")), text(row.get("PrimaryLocation"))]
    locations.extend(text(item.get("Name")) for item in _rows(row.get("secondaryLocations") or []))
    fields = _rows(row.get("requisitionFlexFields") or [])
    metadata = [
        f"{prompt}: {value}"
        for item in fields
        if (prompt := plain(item.get("Prompt"))) and (value := plain(item.get("Value")))
    ]
    description = "\n".join((description, *metadata))
    url = f"{BOARD}/job/{number}"
    return job_record(
        "SAIC",
        row.get("Title"),
        url,
        f"saic:{BOARD}",
        description=description,
        location=" · ".join(dict.fromkeys(filter(None, locations))),
        apply_url=url,
        posted_at=row.get("ExternalPostedStartDate"),
        arrangement=arrangement(row.get("WorkplaceType")),
        requisition=number,
        employer_domain="saic.com",
        **manual_fields(description),
    )


def _request(read_json: ReadJSON, endpoint: str, **options: str) -> dict:
    from .readers import ReadError

    url = f"{API}{endpoint}?" + urlencode({"onlyData": "true", **options})
    try:
        data = read_json(url)
    except ReadError as exc:
        if exc.status not in {500, 502, 503, 504}:
            raise
        data = read_json(url)
    if not isinstance(data, dict):
        raise ValueError("SAIC returned an invalid API response")
    return data


def listing_numbers(read_json: ReadJSON) -> list[str]:
    numbers: list[str] = []
    seen: set[str] = set()
    expected = None
    for _ in range(PAGE_LIMIT):
        offset = len(numbers)
        data = _request(
            read_json,
            READ_LISTING,
            expand="requisitionList.secondaryLocations",
            finder=f"findReqs;siteNumber=CX,facetsList=NONE,limit={LISTING_LIMIT},offset={offset},sortBy=POSTING_DATES_DESC",
        )
        items = _rows(data.get("items"))
        if len(items) != 1 or data.get("hasMore"):
            raise ValueError("SAIC returned an invalid job listing")
        page = items[0]
        total, page_offset = page.get("TotalJobsCount"), page.get("Offset")
        if type(total) is not int or total < 0 or type(page_offset) is not int or page_offset != offset:
            raise ValueError("SAIC returned invalid pagination")
        if expected is None:
            expected = total
        if total != expected:
            raise ListingChanged("SAIC posting count changed during pagination")
        rows = _rows(page.get("requisitionList"))
        if len(rows) > LISTING_LIMIT or offset + len(rows) > total or not rows and offset < total:
            raise ValueError("SAIC returned an incomplete or inconsistent job listing")
        ids = [str(row.get("Id", "")) for row in rows]
        if (
            any(not NUMBER.fullmatch(number) for number in ids)
            or len(set(ids)) != len(ids)
            or seen.intersection(ids)
        ):
            raise ValueError("SAIC returned duplicate or invalid requisitions")
        numbers.extend(ids)
        seen.update(ids)
        if len(numbers) == total:
            return numbers
    raise ValueError("SAIC exceeded its listing page limit")


def details(read_json: ReadJSON, numbers: list[str]) -> list[dict]:
    if (
        not numbers
        or len(numbers) > DETAIL_LIMIT
        or len(set(numbers)) != len(numbers)
        or any(not isinstance(number, str) or not NUMBER.fullmatch(number) for number in numbers)
    ):
        raise ValueError("Invalid SAIC detail request")
    pending = numbers
    jobs = {}
    for _ in range(2):
        data = _request(
            read_json,
            READ_DETAILS,
            expand="all",
            finder="ById;Id=" + " or ".join(pending) + ",siteNumber=CX",
        )
        rows = _rows(data.get("items"))
        if data.get("hasMore"):
            raise ValueError("SAIC returned truncated posting details")
        for row in rows:
            job = posting(row)
            number = job["requisition"]
            if number not in pending or number in jobs:
                raise ValueError("SAIC returned duplicate or unexpected posting details")
            jobs[number] = job
        pending = [number for number in pending if number not in jobs]
        if not pending:
            return [jobs[number] for number in numbers]
    raise ValueError("SAIC did not return complete posting details")


def scan(read_json: ReadJSON) -> list[dict]:
    try:
        numbers = listing_numbers(read_json)
    except ListingChanged:
        numbers = listing_numbers(read_json)
    jobs = []
    for offset in range(0, len(numbers), DETAIL_LIMIT):
        jobs.extend(details(read_json, numbers[offset : offset + DETAIL_LIMIT]))
    return jobs
