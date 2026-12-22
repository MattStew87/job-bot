import pytest

from jobbot.qualification import grade


def posting(description="", **values):
    return {
        "company": "Sample Systems",
        "title": "Data Engineer",
        "url": "https://example.com/jobs/22",
        "description": description,
        **values,
    }


@pytest.mark.parametrize(
    "description,profile,expected",
    [
        (
            "A current Secret security clearance is required.",
            {"clearance": "none", "can_obtain_clearance": True},
            "unsuitable",
        ),
        (
            "Must be able to obtain and maintain a Secret security clearance.",
            {"clearance": "none", "can_obtain_clearance": True},
            "eligible",
        ),
        ("Ability to obtain a Secret clearance is required.", {"clearance": "none"}, "clarify"),
        ("Requires active Secret clearance.", {"clearance": "Top Secret"}, "eligible"),
        ("TS/SCI clearance is required.", {"clearance": "Top Secret"}, "unsuitable"),
        ("Secret clearance preferred.", {"clearance": "none"}, "eligible"),
        (
            "Clearance Required: None. Ability to obtain a Secret clearance.",
            {"clearance": "none", "can_obtain_clearance": True},
            "eligible",
        ),
        (
            "Must hold current Secret clearance or be able to obtain Secret clearance.",
            {"clearance": "none", "can_obtain_clearance": True},
            "eligible",
        ),
        ("Must have an active Secret clearance.", {"clearance": "expired Secret"}, "unsuitable"),
        ("Must have a Public Trust clearance.", {"clearance": "Top Secret"}, "unsuitable"),
    ],
)
def test_clearance_paths(description, profile, expected):
    assert grade(posting(description), profile, {})["decision"] == expected


def test_conflicting_clearance_is_flagged():
    result = grade(
        posting("You must hold current Secret clearance.", clearance="none"), {"clearance": "none"}, {}
    )
    assert result["decision"] == "clarify"
    assert any("conflicting clearance" in reason for reason in result["reasons"])
    assert result["questions"]


@pytest.mark.parametrize(
    "description,profile,expected",
    [
        ("This role does not sponsor visas.", {"needs_sponsorship": True}, "unsuitable"),
        (
            "You must be legally authorized to work in the US without sponsorship.",
            {"authorized": True},
            "clarify",
        ),
        (
            "We cannot provide visa sponsorship.",
            {"authorized": True, "needs_sponsorship": False},
            "eligible",
        ),
        ("Visa sponsorship is available.", {"authorized": False, "needs_sponsorship": True}, "eligible"),
        ("Build data pipelines and review changes.", {"needs_sponsorship": True}, "insufficient"),
        (
            "Work authorization is required. Visa sponsorship is not available.",
            {"authorized": False},
            "unsuitable",
        ),
        ("U.S. citizenship required.", {"authorized": True}, "clarify"),
    ],
)
def test_employer_authorization_and_sponsorship(description, profile, expected):
    assert grade(posting(description), profile, {})["decision"] == expected


@pytest.mark.parametrize(
    "description,profile,preferences,expected",
    [
        (
            "Requires four years of professional development experience.",
            {"years_professional": 2, "years_coding": 6},
            {},
            "unsuitable",
        ),
        (
            "3+ years of coding experience; personal projects count.",
            {"years_coding": 5, "years_professional": 1},
            {},
            "eligible",
        ),
        (
            "<h3>Minimum qualifications</h3><li>Two (2) to four years of experience</li><h3>Preferred qualifications</h3><li>Seven years of AWS experience</li>",
            {"years_professional": 2},
            {"max_required_years": 3},
            "eligible",
        ),
        (
            "Requires 2 years of experience with Terraform.",
            {"years_professional": 4, "skills": ["Terraform"]},
            {},
            "clarify",
        ),
        (
            "Minimum 18 months of experience with Terraform or Pulumi.",
            {"tool_years": {"Pulumi": 2}},
            {},
            "eligible",
        ),
        (
            "Requires 2 years of experience with Python and SQL.",
            {"tool_years": {"Python": 3, "SQL": 1}},
            {},
            "unsuitable",
        ),
        (
            "Requires 2 years of professional experience with Kubernetes.",
            {"tool_years": {"Kubernetes": 3}, "years_professional": 4},
            {},
            "clarify",
        ),
        (
            "Requires 5 years of professional experience or equivalent training.",
            {"years_professional": 2},
            {"max_required_years": 3},
            "clarify",
        ),
        (
            "5 years of experience preferred, but 2 years of professional experience required.",
            {"years_professional": 1},
            {},
            "unsuitable",
        ),
        (
            "Join a company with 16 years of experience. Build data pipelines.",
            {"years_professional": 2},
            {"max_required_years": 3},
            "eligible",
        ),
        (
            "Build data pipelines. Requires 4 years or more of experience.",
            {"years_professional": 5},
            {"max_required_years": 3},
            "unsuitable",
        ),
    ],
)
def test_scoped_experience(description, profile, preferences, expected):
    assert grade(posting(description), profile, preferences)["decision"] == expected


@pytest.mark.parametrize(
    "job,profile,preferences,expected",
    [
        (
            posting("Building pipelines.", salary_min=85_000, salary_max=110_000),
            {},
            {"min_salary": 115_000},
            "unsuitable",
        ),
        (
            posting("Building pipelines.", salary_min=85_000, salary_max=125_000),
            {},
            {"min_salary": 115_000},
            "eligible",
        ),
        (posting("Annual base salary from $105,000."), {}, {"min_salary": 110_000}, "insufficient"),
        (posting("Annual base salary up to $108k."), {}, {"min_salary": 110_000}, "unsuitable"),
        (
            posting("Base salary $100,000 CAD; base pay $65/hour."),
            {},
            {"min_salary": 110_000},
            "insufficient",
        ),
        (
            posting("Annual base salary $100k–$125k.", salary_max=96_000),
            {},
            {"min_salary": 110_000},
            "clarify",
        ),
        (
            posting("Build pipelines."),
            {},
            {"min_salary": 110_000, "apply_with_missing_terms": True},
            "eligible",
        ),
        (
            posting("Build pipelines.", location="Remote (United States)", arrangement="remote"),
            {"country": "Canada"},
            {"arrangements": ["remote"]},
            "unsuitable",
        ),
        (
            posting("This is a fully remote role. Applicants must reside in Colorado or California."),
            {"state": "Oregon"},
            {},
            "unsuitable",
        ),
        (
            posting("This is a fully remote role. Applicants must reside in Colorado or California."),
            {},
            {"locations": ["California"]},
            "clarify",
        ),
        (
            posting("Build pipelines.", location="Remote in the US except California"),
            {"state": "CA"},
            {"arrangements": ["remote"]},
            "unsuitable",
        ),
        (
            posting("Build pipelines.", location="Reno, NV", arrangement="hybrid"),
            {},
            {"locations": ["California"], "arrangements": ["remote"]},
            "unsuitable",
        ),
        (
            posting("You must work onsite three days every week.", arrangement="remote"),
            {},
            {"arrangements": ["remote"]},
            "clarify",
        ),
        (
            posting("Build pipelines.", location="Portland, OR or remote"),
            {},
            {"arrangements": ["remote"]},
            "eligible",
        ),
        (posting("Build pipelines."), {}, {"arrangements": ["remote"]}, "insufficient"),
        (posting("This is a remote role in Europe."), {"country": "United States"}, {}, "unsuitable"),
    ],
)
def test_work_location_and_compensation(job, profile, preferences, expected):
    assert grade(job, profile, preferences)["decision"] == expected


def test_required_skill_gap_and_preferred_skill_ranking():
    job = posting(
        "Maintain data pipelines.", required_skills=["PostgreSQL"], preferred_skills=["Python"]
    )
    required = grade(job, {"skills": ["Postgres"]}, {"roles": ["Data Engineer"]})
    preferred = grade(job, {"skills": ["Postgres", "Python"]}, {"roles": ["Data Engineer"]})
    unknown = grade(job, {"skills": ["Python"]}, {"roles": ["Data Engineer"]})
    absent = grade(job, {"skills": ["Python"], "missing_skills": ["PostgreSQL"]}, {})
    assert required["decision"] == preferred["decision"] == "eligible"
    assert 0 <= required["score"] < preferred["score"] <= 100
    assert unknown["decision"] == "clarify"
    assert any("postgresql" in question for question in unknown["questions"])
    assert absent["decision"] == "unsuitable"


def test_hard_exclusions_are_distinct_from_missing_posting():
    assert grade(posting(), {}, {})["decision"] == "insufficient"
    assert (
        grade(posting(), {}, {"excluded_companies": ["Sample Systems, Inc."]})["decision"]
        == "unsuitable"
    )
    assert grade(posting("Build pipelines.", closed=True), {}, {})["decision"] == "unsuitable"
    assert (
        grade(
            posting("Build pipelines.", title="Maintenance Technician"), {}, {"roles": ["Data Engineer"]}
        )["decision"]
        == "unsuitable"
    )


def test_input_validation_and_pure_deterministic_output():
    job = posting("Required: SQL", required_skills=["SQL"])
    profile = {"skills": ["SQL"]}
    first = grade(job, profile, {})
    second = grade(job, profile, {})
    assert first == second
    assert profile == {"skills": ["SQL"]}
    assert job["required_skills"] == ["SQL"]
    with pytest.raises(ValueError):
        grade(job, {"years_professional": float("nan")}, {})
    with pytest.raises(ValueError):
        grade(job, {"skills": "SQL"}, {})


def test_equivalent_route_does_not_split_a_conjunctive_requirement():
    result = grade(
        posting("We need 3 years of experience with Python and SQL or equivalent training."),
        {"tool_years": {"Python": 3}},
        {},
    )
    assert result["decision"] == "clarify"
    assert any("python and sql" in reason for reason in result["reasons"])


@pytest.mark.parametrize(
    "text", ["Applicants must be U.S.-based.", "Work from anywhere in the US except California."]
)
def test_explicit_remote_scope_does_not_cover_foreign_residence(text):
    assert grade(posting(text), {"country": "United Kingdom"}, {})["decision"] == "unsuitable"


def test_salary_parses_currency_code_and_shared_thousands_units():
    assert (
        grade(posting("Pay range: USD 100 to 140k per year."), {}, {"min_salary": 120_000})["decision"]
        == "eligible"
    )
