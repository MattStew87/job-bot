import json
from urllib.parse import parse_qs, urlsplit

import pytest

from jobbot import saic
from jobbot.readers import ReadError, fetch_source, identities, import_posting


def row(number, **fields):
    return {
        "Id": str(number),
        "Title": "Platform Engineer",
        "ExternalDescriptionStr": "<p>Build APIs.</p>",
        "ExternalQualificationsStr": "<p>Deploy production software.</p>",
        "PrimaryLocation": "Boston",
        "WorkplaceType": "Hybrid",
        "secondaryLocations": [{"Name": "New York"}],
        "requisitionFlexFields": [
            {"Prompt": "Minimum Clearance Required", "Value": "None"},
            {"Prompt": "Clearance Level Must Be Able to Obtain", "Value": "Secret"},
        ],
        **fields,
    }


def listing(offset, total, numbers):
    return {
        "items": [
            {
                "Offset": offset,
                "TotalJobsCount": total,
                "requisitionList": [{"Id": number} for number in numbers],
            }
        ]
    }


SOURCE = {"kind": "saic", "name": "SAIC", "locator": "saic", "enabled": True}


def endpoint_reader(callback):
    def reader(url):
        assert url.startswith(saic.API)
        query = parse_qs(urlsplit(url).query)
        assert query.get("onlyData") == ["true"]
        (finder,) = query["finder"]
        if "findReqs" in finder:
            offset = int(finder.split("offset=")[1].split(",")[0])
            return json.dumps(callback(offset, []))
        assert query.get("expand") == ["all"]
        numbers = finder.split("ById;Id=")[1].split(",")[0].split(" or ")
        return json.dumps(callback(None, numbers))

    return reader


def test_saic_listing_recovers_count_drift_and_preserves_manual_clearance_metadata():
    offsets, requests = [], []

    def callback(offset, numbers):
        if offset is None:
            requests.append(numbers)
            return {"items": [row(number) for number in reversed(numbers)]}
        offsets.append(offset)
        response = [(0, 2, ["1"]), (1, 3, ["2"]), (0, 2, ["T8765432"]), (1, 2, ["7654321"])][
            len(offsets) - 1
        ]
        return listing(*response)

    jobs = fetch_source(SOURCE, reader=endpoint_reader(callback))
    assert offsets == [0, 1, 0, 1]
    assert requests == [["T8765432", "7654321"]]
    assert [job["requisition"] for job in jobs] == ["T8765432", "7654321"]
    job = jobs[0]
    assert job["location"] == "Hybrid · Boston · New York" and job["arrangement"] == "hybrid"
    assert "Deploy production software." in job["description"]
    assert (
        job["manual"] and job["minimum_clearance"] == "None" and job["clearance_to_obtain"] == "Secret"
    )
    assert job["requires_clearance"] is False
    assert f"oracle:{saic.HOST}:T8765432" in identities(job)
    assert "req:saic.com:t8765432" in identities(job)


@pytest.mark.parametrize(
    "case",
    [
        "repeat",
        "count-drift",
        "wholly-missing",
        "empty-middle",
        "duplicate-detail",
        "surprise-detail",
        "truncated-details",
        "out-of-range",
        "false-count",
    ],
)
def test_saic_never_publishes_partial_or_malformed_results(case):
    offsets, details = [], []

    def callback(offset, numbers):
        if offset is None:
            details.append(numbers)
            return {
                "items": []
                if case == "wholly-missing"
                else [row("1"), row("1")]
                if case == "duplicate-detail"
                else [row("1"), row("9")]
                if case == "surprise-detail"
                else [row("1"), row("2")],
                "hasMore": case == "truncated-details",
            }
        offsets.append(offset)
        if case == "out-of-range":
            return listing(offset, 0, ["1"])
        if case == "false-count":
            return listing(offset, True, ["1"])
        count = 3 if case == "count-drift" and offset else 2
        numbers = (
            [] if case == "empty-middle" and offset else ["1" if case == "repeat" or not offset else "2"]
        )
        return listing(offset, count, numbers)

    with pytest.raises(ValueError):
        fetch_source(SOURCE, reader=endpoint_reader(callback))
    if case == "count-drift":
        assert offsets == [0, 1, 0, 1] and details == []
    if case == "wholly-missing":
        assert len(details) == 2


def test_saic_recovers_only_missing_details_and_keeps_publisher_order():
    requested = []

    def callback(offset, numbers):
        if offset is not None:
            return listing(offset, 2, ["7", "6"])
        requested.append(numbers)
        published = row(
            numbers[-1], ExternalDescriptionStr=None, ExternalPostedStartDate="2026-08-05T08:00:00Z"
        )
        return {"items": [published]}

    jobs = fetch_source(SOURCE, reader=endpoint_reader(callback))
    assert requested == [["7", "6"], ["7"]]
    assert [job["requisition"] for job in jobs] == ["7", "6"]
    assert jobs[0]["posted_at"] == "2026-08-05T08:00:00+00:00"


def test_saic_import_is_scoped_to_oracle_requisition_not_the_career_site_slug():
    public_posting = "https://jobs.saic.com/jobs/19008379-example-engineer"
    assert saic.is_posting(public_posting)
    assert saic.requisition({"url": public_posting}) is None
    assert saic.requisition({"url": public_posting, "description": "Job ID: 8765432"}) == "8765432"
    assert (
        saic.requisition({"url": "https://example.com/jobs/1", "description": "Job ID: 8765432"}) is None
    )
    assert (
        saic.job_number("https://fake.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX/job/123")
        is None
    )

    def callback(offset, numbers):
        assert offset is None and numbers == ["T8765432"]
        return {
            "items": [
                row("T8765432", ExternalDescriptionStr="<p>Must possess an active Secret clearance.</p>")
            ]
        }

    job = import_posting(
        f"{saic.BOARD}/job/T8765432/apply?utm_source=example", reader=endpoint_reader(callback)
    )
    assert job["url"] == f"{saic.BOARD}/job/T8765432"
    assert job["requires_clearance"] is True


def test_saic_accepts_explicit_empty_board_and_retries_only_transient_status():
    attempts = []

    def reader(url):
        attempts.append(url)
        if len(attempts) == 1:
            raise ReadError("Temporary failure", status=503)
        return json.dumps(listing(0, 0, []))

    assert fetch_source(SOURCE, reader=reader) == []
    assert len(attempts) == 2 and attempts[0] == attempts[1]
