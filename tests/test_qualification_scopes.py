import pytest

from jobbot.qualification import grade


def decide(description, profile=None, preferences=None, **fields):
    job = {
        "company": "Example",
        "title": "Software Engineer",
        "url": "https://jobs.example/engineering",
        "description": description,
        **fields,
    }
    result = grade(job, profile or {}, preferences or {})
    if result["decision"] in {"clarify", "insufficient"}:
        assert result["questions"]
    return result["decision"]


@pytest.mark.parametrize(
    "requirement",
    [
        "Must be fluent in both written and spoken Italian.",
        "German fluency is mandatory.",
        "Requirements:\nFluency in Portuguese",
        "You must be available for rotating night shifts.",
        "Participation in the on-call rotation is required.",
        "Requirements:\nWeekend availability",
        "Experience supervising direct reports is required.",
    ],
)
def test_personal_requirements_need_candidate_evidence(requirement):
    assert decide(requirement, {"skills": ["Italian", "SQL"]}) == "clarify"


def test_optional_personal_terms_are_not_conditions():
    text = "Design web services. We prefer bilingual candidates. Weekend shifts are optional."
    assert decide(text) == "eligible"


def test_scoped_leadership_is_not_general_experience():
    text = "Must have 18 months managing direct reports alongside coding."
    profile = {"years_professional": 8, "years_coding": 8}
    assert decide(text, profile) == "clarify"
    assert decide(text, profile | {"tool_years": {"people management": 2}}) == "eligible"
    assert decide(text, profile | {"tool_years": {"people management": 1}}) == "unsuitable"


def test_skill_and_tenure_have_independent_evidence():
    profile = {"years_professional": 3, "professional_tool_years": {"Rust": 1}}
    assert decide("Three years of professional experience and Rust required.", profile) == "eligible"
    assert decide("Three years of professional experience and rust required.", profile) == "eligible"
    assert decide("Three years of professional experience and Scala required.", profile) == "clarify"
    assert decide("Three years of professional experience with Rust required.", profile) == "unsuitable"
    assert (
        decide("Three years of professional experience and 2 years with Rust required.", profile)
        == "unsuitable"
    )


def test_fixed_employment_term_is_not_a_prior_experience_minimum():
    text = "Work on a 24-month contract. Six months of SQL experience required."
    assert decide(text, {"tool_years": {"SQL": 1}, "years_professional": 1}) == "eligible"
    assert decide(text, {"tool_years": {"SQL": 0}, "years_professional": 1}) == "unsuitable"
    assert decide("The 12-month contract requires SQL.", {"missing_skills": ["SQL"]}) == "unsuitable"


def test_degree_alternative_requires_evidence_for_one_complete_path():
    text = "A degree in applied mathematics or at least three years of paid experience is required."
    assert decide(text, {"years_professional": 4}) == "eligible"
    assert decide(text, {"years_professional": 1}) == "clarify"
    both = "A degree in physics or mathematics and three years of paid experience are required."
    assert decide(both, {"years_professional": 4}) == "clarify"


def test_explicit_citizenship_and_sponsorship_are_independent():
    text = "The customer requires U.S. citizenship."
    assert decide(text, {"authorized": True}) == "clarify"
    assert decide(text, {"authorized": True, "us_citizen": False}) == "unsuitable"
    assert decide("We are able to offer visa sponsorship.", {"needs_sponsorship": True}) == "eligible"
    assert (
        decide("We are not able to offer visa sponsorship.", {"needs_sponsorship": True}) == "unsuitable"
    )


def test_rejected_credential_is_not_a_second_requirement():
    text = "Active Secret clearance required. We cannot accept Confidential clearance alone."
    assert decide(text, {"clearance": "Confidential"}) == "unsuitable"
    assert decide(text, {"clearance": "Top Secret"}) == "eligible"
    assert decide("Must be able to obtain security clearance.", {"clearance": "none"}) == "clarify"


@pytest.mark.parametrize(
    "active,obtain,expected",
    [
        ("None", "None", "eligible"),
        ("None", "Secret", "clarify"),
        ("Secret", "None", "unsuitable"),
        ("Secret", "Secret", "unsuitable"),
    ],
)
def test_clearance_fields_are_independent(active, obtain, expected):
    text = f"Minimum Clearance Required: {active}\nClearance Level Must Be Able to Obtain: {obtain}"
    assert decide(text, {"clearance": "none"}) == expected


def test_obtain_none_does_not_resolve_conflicting_active_levels():
    text = "Minimum Clearance Required: Secret\nClearance Level Must Be Able to Obtain: None"
    assert decide(text, {"clearance": "Secret"}, clearance="None") == "clarify"


def test_onsite_days_and_work_at_home_can_form_a_hybrid_week():
    text = "Mondays are in person. Work from home the remaining four days."
    assert decide(text, {}, {"arrangements": ["hybrid"]}, arrangement="hybrid") == "eligible"
    text = "The role is on site on all weekdays. There is no option to work remotely."
    assert decide(text, {}, {"arrangements": ["remote"]}, arrangement="remote") == "clarify"
    text = "The job is on-site five days per week."
    assert decide(text, {}, {"arrangements": ["remote"]}, arrangement="remote") == "clarify"


def test_remote_requires_evidence_for_requested_location():
    prefs = {"locations": ["United States"]}
    job = {"arrangement": "remote"}
    assert decide("Build observability tools.", {"country": "US"}, prefs, **job) == "insufficient"
    assert (
        decide("Work remotely from anywhere in the US.", {"country": "US"}, prefs, **job) == "eligible"
    )
    prefs["apply_with_missing_terms"] = True
    assert decide("Develop services.", {}, prefs, arrangement="hybrid") == "eligible"
    assert (
        decide("Develop services.", {}, prefs, arrangement="hybrid", location="Canada") == "unsuitable"
    )


def test_state_restrictions_require_a_list_and_confirmed_residence():
    job = {"arrangement": "remote", "location": "United States"}
    text = "Only residents of OR, WA or ID may apply."
    assert decide(text, {"state": "WA"}, **job) == "eligible"
    assert decide(text, {"state": "UT"}, **job) == "unsuitable"
    assert decide(text, {"country": "US"}, **job) == "clarify"
    text = "We hire in approved U.S. states."
    assert decide(text, {"state": "WA"}, **job) == "insufficient"
    text = "We hire in approved U.S. states: ME, NH and VT."
    assert decide(text, {"state": "WA"}, **job) == "unsuitable"
    text = "Our team supports remote hires in OR and ID only."
    assert decide(text, {"state": "WA"}, **job) == "unsuitable"
    text = "Remote workers must reside in Ireland."
    assert decide(text, {"state": "WA"}, **job) == "insufficient"
    text = "Remote workers must reside in Oregon."
    assert decide(text, {"state": "WA"}, **job) == "unsuitable"
    text = "We prefer candidates based in Nevada. Write services for regional clients."
    assert decide(text, {"state": "WA"}, **job) == "eligible"


def test_radius_is_not_established_by_a_state_match():
    text = "Candidates must already reside within 20 miles of Albany, NY."
    assert decide(text, {"state": "NY"}) == "clarify"
    assert decide(text, {"location": "Buffalo, NY"}) == "clarify"
    assert decide(text, {"location": "Albany, NY"}) == "eligible"
