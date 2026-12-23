import pytest

from jobbot.qualification import grade


def decision(text, profile=None, preferences=None, **fields):
    job = {
        "title": "Software Engineer",
        "company": "Example",
        "description": "Maintain network services.\n" + text,
        **fields,
    }
    result = grade(job, profile or {}, preferences or {})
    if result["decision"] in {"insufficient", "clarify"}:
        assert result["questions"]
    return result["decision"]


@pytest.mark.parametrize(
    "condition",
    [
        "a certified public accountant",
        "travel to customer sites every quarter",
        "attending a company offsite in person",
        "conversational German",
        "experience in aviation safety",
        "prior actuarial research experience",
    ],
)
def test_obligations_do_not_leak_from_preferences(condition):
    assert decision(f"Requirements:\n{condition}") == "clarify"
    assert decision(f"Preferred qualifications:\n{condition}") == "eligible"


def test_required_evidence_does_not_follow_from_technical_skills():
    profile = {"skills": ["Python", "automated testing"]}
    assert decision("Please submit a resume.", profile) == "eligible"
    assert decision("Applicants must attach two writing samples.", profile) == "clarify"
    assert (
        decision("Python and knowledge of flight control regulations are required.", profile)
        == "clarify"
    )
    assert decision("Advanced Python skills are required.", profile) == "eligible"
    assert decision("Travel is not required.", profile) == "eligible"


def test_generic_skill_must_be_backed_by_a_specific_example():
    text = "Experience with a relational database is essential."
    assert decision(text, {"skills": ["MongoDB"]}) == "clarify"
    assert decision(text, {"skills": ["SQLite"]}) == "eligible"
    text = "Our services use Ruby and Java. Experience with both languages is mandatory."
    fields = {"required_skills": ["Ruby", "Java"]}
    assert decision(text, {"skills": ["Ruby"]}, **fields) == "clarify"
    assert decision(text, {"skills": ["Ruby", "Java"]}, **fields) == "eligible"
    assert (
        decision("Experience with both languages is mandatory.", {"skills": ["Ruby", "Java"]})
        == "clarify"
    )


def test_duties_and_role_evidence_are_distinct():
    text = "Applicants must have served as a release manager."
    profile = {"employment": [{"role": "Engineer", "work": "Supported a release manager."}]}
    assert decision(text, profile) == "clarify"
    assert decision(text, {"employment": [{"role": "Release Manager"}]}) == "eligible"
    assert decision(text, {"employment": [{"work": "Served as a release manager."}]}) == "eligible"
    assert decision("You will work with a release manager.", profile) == "eligible"


def test_domain_duration_requires_scoped_years():
    text = "Candidates need two years of professional experience maintaining fraud detection systems."
    profile = {"years_professional": 9, "skills": ["fraud detection systems"]}
    assert decision(text, profile) == "clarify"
    profile["professional_tool_years"] = {"fraud detection systems": 2}
    assert decision(text, profile) == "eligible"
    assert decision("Two years of professional development experience required.", profile) == "eligible"
    assert decision("Two years as a clinical research coordinator are required.", profile) == "clarify"


def test_independent_skill_does_not_inherit_duration():
    profile = {"tool_years": {"Docker": 4}, "skills": ["Kafka"]}
    assert decision("We require 3 years of Docker and a background using Kafka.", profile) == "eligible"
    assert decision("We require 3 years of Docker and Kafka.", profile) == "clarify"
    assert (
        decision(
            "We require 3 years of Docker and a background using Kafka.", {"tool_years": {"Docker": 4}}
        )
        == "clarify"
    )


def test_uncertain_location_is_not_an_offer_of_choice():
    prefs = {"arrangements": ["remote"], "locations": ["United States"]}
    fields = {"location": "United States", "arrangement": "unknown"}
    profile = {"country": "US"}
    assert (
        decision("We have yet to decide whether this is a fully remote role.", profile, prefs, **fields)
        == "insufficient"
    )
    assert decision("This is a fully remote role.", profile, prefs, **fields) == "eligible"
    assert (
        decision("The role is fully remote. The job is onsite.", profile, prefs, **fields) == "clarify"
    )
    assert (
        decision("Fully remote work. Office equipment will be provided.", profile, prefs, **fields)
        == "eligible"
    )
    assert (
        decision("The role is onsite.", profile, prefs, **(fields | {"arrangement": "remote"}))
        == "clarify"
    )
    fields = {"location": "Seattle, WA or Tacoma, WA", "arrangement": "hybrid"}
    prefs = {"locations": ["Seattle, WA"]}
    assert decision("Office assignment is still pending.", profile, prefs, **fields) == "insufficient"
    assert decision("Choose either office.", profile, prefs, **fields) == "eligible"


def test_unpublished_scope_is_distinct_from_unsatisfied_scope():
    fields = {"location": "United States", "arrangement": "remote"}
    profile = {"state": "UT"}
    assert decision("We can hire in certain states.", profile, **fields) == "insufficient"
    assert decision("We can hire in certain states: AZ or UT.", profile, **fields) == "eligible"
    assert decision("We can hire in certain states: AZ or MT.", profile, **fields) == "unsuitable"


def test_unknown_requirement_can_coexist_with_known_tools():
    profile = {"skills": ["Python"]}
    assert (
        decision("Python and another language specified in an attachment are mandatory.", profile)
        == "insufficient"
    )
    assert decision("Responsibilities will be announced next month.", profile) == "insufficient"
    assert decision("Python is required. Optional tools will be announced later.", profile) == "eligible"


def test_citizenship_is_not_authorization():
    text = "Eligibility is limited to United States citizens."
    profile = {"authorized": True}
    assert decision(text, profile) == "clarify"
    assert decision(text, profile | {"us_citizen": True}) == "eligible"
    profile["us_citizen"] = False
    assert decision(text, profile) == "unsuitable"
    assert decision("Eligibility is not limited to United States citizens.", profile) == "eligible"
    assert (
        decision("Eligibility is limited to US citizens or permanent residents.", profile) == "clarify"
    )
    assert (
        decision("Eligibility is limited to US citizens or authorized workers.", profile) == "eligible"
    )
    assert decision(text, profile, requires_us_citizenship=False) == "clarify"
    assert decision(text + " US citizenship is not required.", profile) == "clarify"
