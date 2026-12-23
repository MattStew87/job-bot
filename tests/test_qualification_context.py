import pytest

from jobbot.qualification import grade


def decide(text, profile=None, preferences=None, **fields):
    job = {"company": "Example", "title": "Software Engineer", "description": text, **fields}
    result = grade(job, profile or {}, preferences or {})
    if result["decision"] in {"clarify", "insufficient"}:
        assert result["questions"]
    return result["decision"]


@pytest.mark.parametrize(
    "title,work,expected",
    [
        ("Software Developer", "Design new HTTP endpoints for partners.", "eligible"),
        ("Server Side Engineer", "Maintain payment services.", "eligible"),
        ("Frontend Developer", "Build interfaces using APIs.", "unsuitable"),
        ("API Engineering Manager", "Own the new API.", "unsuitable"),
        ("Sales Engineer, Backend", "Explain our services to buyers.", "unsuitable"),
        ("Software Engineer", "Partner with another team to build APIs.", "insufficient"),
        ("Software Engineer", "Build interfaces using third-party APIs.", "insufficient"),
        ("Software Engineer", "Build products. Assignments will be provided later.", "insufficient"),
    ],
)
def test_specialty_needs_a_matching_title_or_direct_duties(title, work, expected):
    assert decide(work, preferences={"roles": ["Backend Engineer"]}, title=title) == expected


def test_duties_can_match_a_lower_ranked_specialty():
    prefs = {"roles": ["Platform Engineer", "Data Engineer"]}
    assert decide("Develop batch pipelines for accounting.", preferences=prefs) == "eligible"
    assert decide("Operate an internal platform for deployments.", preferences=prefs) == "eligible"


def test_tenure_uses_one_matching_employment_record_without_adding_overlaps():
    text = "At least two years of platform engineering experience required."
    role = {"role": "Platform Developer", "duration": "18 months"}
    profile = {"years_professional": 6, "employment": [role, dict(role)]}
    assert decide(text, profile) == "clarify"
    profile["employment"][0] = {"role": "Software Engineer", "duration": "4 years"}
    assert decide(text, profile) == "clarify"
    profile["employment"][0] = {"role": "Platform Engineer", "duration": "24 months"}
    assert decide(text, profile) == "eligible"


def test_duration_of_role_does_not_prove_duration_of_tool_use():
    profile = {
        "employment": [{"role": "Platform Engineer", "duration": "5 years", "work": "Used Redis."}],
        "skills": ["Redis"],
    }
    assert decide("Three years with Redis required.", profile) == "clarify"


def test_independent_skill_before_or_after_tenure():
    profile = {"tool_years": {"Postgres": 3, "dbt": 1}, "missing_skills": ["Java"]}
    text = "Requirements include three years using PostgreSQL and exposure to dbt."
    assert decide(text, profile) == "eligible"
    assert decide("Java experience and three years using PostgreSQL required.", profile) == "unsuitable"
    assert (
        decide("Three years using Postgres, plus familiarity with Julia required.", profile) == "clarify"
    )


def test_preferred_and_required_lists_keep_their_own_scope():
    profile = {"years_professional": 3, "skills": ["SQL", "Python"], "missing_skills": ["Go"]}
    text = (
        "SQL and Python required, Go preferred. We require 2 years of paid development. "
        "Our ideal applicant has 7 years working with Go. No Go experience is necessary."
    )
    assert decide(text, profile, {"max_required_years": 3}) == "eligible"
    assert (
        decide("Build services. We prefer 5 years using Go and 4 years using Java.", profile)
        == "eligible"
    )
    assert decide("SQL, Python and Go required, Scala optional.", profile) == "unsuitable"


def test_scoped_evidence_and_aliases_are_independent_of_general_tenure():
    profile = {
        "tool_years": {"Apache Kafka": 5},
        "professional_tool_years": {"Apache Kafka": 1},
        "missing_skills": ["Apache Spark"],
    }
    assert decide("We require a year working professionally with Kafka.", profile) == "eligible"
    assert decide("We need two years using Kafka professionally.", profile) == "unsuitable"
    assert decide("Must have two years using Spark or three years using Pulsar.", profile) == "clarify"
    assert decide("Two years of Spark experience required.", profile) == "unsuitable"


def test_inclusive_coding_time_is_separate_from_professional_minimum():
    text = "We require 7 years writing code, including open-source projects, and 3 years in paid development."
    assert decide(text, {"years_coding": 8, "years_professional": 3}) == "eligible"
    assert decide(text, {"years_coding": 8, "years_professional": 2}) == "unsuitable"


def test_on_call_experience_cannot_establish_future_availability():
    past = "Prior on-call experience required."
    profile = {"employment": [{"work": "Participated in the on-call rota."}]}
    assert decide(past, profile) == "eligible"
    assert decide(past, {"employment": [{"work": "Never joined the on-call rota."}]}) == "clarify"
    assert decide(past + " Must join the on-call rota.", profile) == "clarify"
    assert decide("Must be available on Sundays for maintenance.", profile) == "clarify"


def test_specialized_context_needs_direct_evidence():
    profile = {"skills": ["Python"]}
    assert decide("We expect fluency in Python.", profile) == "eligible"
    assert decide("We expect fluency in Python and Japanese.", profile) == "clarify"
    assert decide("Must conduct meetings in English and Italian.", profile) == "clarify"
    assert (
        decide("Must know Python and have worked with ClickHouse in production.", profile) == "clarify"
    )
    prod = "Candidates must have used Redis in production."
    assert decide(prod, {"skills": ["Redis"]}) == "clarify"
    assert decide(prod, {"professional_tool_years": {"Redis": 1}}) == "clarify"
    assert decide(prod, {"production_tool_years": {"Redis": 1}}) == "eligible"
    assert decide(prod, {"employment": [{"work": "Used Redis in a lab."}]}) == "clarify"
    assert decide(prod, {"employment": [{"work": "Operated Redis in production."}]}) == "eligible"
    text = "Candidates must have worked under ISO 27001."
    assert decide(text, profile) == "clarify"
    assert decide(text, {"employment": [{"work": "Implemented ISO 27001 controls."}]}) == "eligible"


def test_paid_work_and_production_evidence_remain_separate():
    paid = {"professional_tool_years": {"Postgres": 3, "Redis": 1}}
    assert decide("Must have used PostgreSQL professionally.", paid) == "eligible"
    assert decide("Production experience with PostgreSQL is required.", paid) == "clarify"
    assert decide("We require two years using PostgreSQL in production.", paid) == "clarify"
    assert decide("We require two years using Redis in paid production work.", paid) == "unsuitable"
    live = paid | {"production_tool_years": {"PostgreSQL": 1.5, "Redis": 0}}
    assert decide("We require two years using Postgres in production.", live) == "unsuitable"
    assert decide("We require 18 months of production experience with Postgres.", live) == "eligible"
    assert decide("We require production experience with Postgres or Redis.", live) == "eligible"
    assert decide("We require production experience with Postgres and Redis.", live) == "unsuitable"
    assert decide("We require production experience with Postgres and Docker.", live) == "clarify"
    assert (
        decide("We require two years of production experience.", {"years_professional": 8}) == "clarify"
    )
    assert decide("Build services. Production experience with Redis is preferred.", paid) == "eligible"
    role = {"employment": [{"duration": "4 years", "work": "Used Redis in production."}]}
    assert decide("We require two years using Redis in production.", role) == "clarify"


@pytest.mark.parametrize(
    "text",
    [
        "We require production experience with C++.",
        "Must have professional experience with Python in production.",
        "Prior Python experience in production is required.",
        "We require production experience with Apache Kafka or C#.",
        "We require production experience with Python and Apache Kafka.",
    ],
)
def test_production_requirements_respect_context_and_language_names(text):
    paid = {"Python": 2, "Apache Kafka": 1, "C++": 1}
    assert decide(text, {"professional_tool_years": paid}) == "clarify"
    assert decide(text, {"production_tool_years": paid}) == "eligible"


@pytest.mark.parametrize(
    "work",
    [
        "Used Redis in a lab and Python in production.",
        "Used Redis in non-production environments.",
        "Operated PostgreSQL in production. Tested Redis in staging.",
    ],
)
def test_production_evidence_must_describe_the_same_tool(work):
    assert decide("Must have used Redis in production.", {"employment": [{"work": work}]}) == "clarify"


def test_explicit_national_option_and_residence_limits():
    profile = {"state": "WA"}
    job = {"arrangement": "remote", "location": "Dallas, TX / United States remote"}
    assert decide("Build backend services.", profile, **job) == "eligible"
    assert decide("Build backend services.", {"country": "CA"}, **job) == "unsuitable"
    assert decide("Hiring is limited to residents of NM or UT.", profile, **job) == "unsuitable"
    text = "Must reside in the Eastern or Central time zone."
    assert decide(text, profile, **job) == "unsuitable"
    assert decide(text, {"state": "FL"}, **job) == "clarify"


def test_limited_remote_day_does_not_override_explicit_hybrid_schedule():
    assert (
        decide(
            "Remote work is possible on Wednesdays. Work in our office the remaining days.",
            preferences={"arrangements": ["remote"]},
            arrangement="hybrid",
        )
        == "unsuitable"
    )


def test_explicit_citizenship_or_work_authorization():
    profile = {"authorized": True, "us_citizen": False}
    assert decide("Employees must be U.S. citizens.", profile) == "unsuitable"
    assert decide("Employees must be US citizens or be authorized to work here.", profile) == "eligible"
    assert decide("Employees must be US citizens.", {"authorized": True}) == "clarify"


def test_unavailable_terms_and_starting_salary():
    assert decide("Required skills are listed in an attachment.") == "insufficient"
    prefs = {"min_salary": 95_000}
    assert decide("Annual base salaries start at $98k.", preferences=prefs) == "eligible"
    assert decide("Annual base salaries start at $90k.", preferences=prefs) == "insufficient"


def test_malformed_employment_is_rejected():
    with pytest.raises(ValueError):
        decide("Operate batch pipelines.", {"employment": [{"duration": 12}]})
