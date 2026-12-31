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


def test_excluded_title_terms_are_whole_phrases_and_override_target_matches():
    prefs = {"roles": ["Data Engineer"], "excluded_title_terms": ["Senior", "team lead", "sr"]}
    for title in ("Senior Data Engineer", "Sr. Data Engineer", "Data Engineer, Team-Lead"):
        job = posting("Build data pipelines.", title=title)
        assert grade(job, {}, prefs)["decision"] == "unsuitable"
    assert grade(posting("Build pipelines with senior colleagues."), {}, prefs)["decision"] == "eligible"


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


@pytest.mark.parametrize(
    "text,arrangement",
    [
        (
            "Willingness to be hybrid with us in either our Reno or Sparks office 2-3 days a week.",
            "hybrid",
        ),
        ("Employees must work in our office three days per week.", "hybrid"),
        ("The position is in person two days each week.", "hybrid"),
        ("This is an in-person role at our Reno office.", "onsite"),
        ("Candidates must work in person in our Reno office.", "onsite"),
    ],
)
def test_explicit_office_schedule_resolves_arrangement(text, arrangement):
    job = posting("Build pipelines. " + text, location="Reno, NV")
    assert grade(job, {}, {"arrangements": [arrangement]})["decision"] == "eligible"
    other = "onsite" if arrangement == "hybrid" else "hybrid"
    assert grade(job, {}, {"arrangements": ["remote", other]})["decision"] == "unsuitable"
    assert grade({**job, "arrangement": "remote"}, {}, {})["decision"] == "clarify"


def test_regular_office_attendance_excludes_remote_without_assuming_a_full_week():
    job = posting(
        "We expect engineers to meet regularly in-person in either our Reno or Sparks office "
        "(engineers from the area are welcome).",
        location="Reno, NV",
    )
    assert grade(job, {}, {"arrangements": ["hybrid", "onsite"]})["decision"] == "eligible"
    assert grade(job, {}, {"arrangements": ["remote"]})["decision"] == "unsuitable"
    assert grade({**job, "arrangement": "hybrid"}, {}, {})["decision"] == "eligible"


@pytest.mark.parametrize(
    "text",
    [
        "You may meet regularly in person at our Reno office.",
        "Working in our office two days per week is optional.",
        "We offer in-person interviews at our office.",
        "Finalists must meet in person at our office for an interview.",
        "Willingness to be hybrid is preferred.",
    ],
)
def test_optional_office_or_interview_does_not_establish_a_schedule(text):
    job = posting("Build pipelines. " + text)
    assert "arrangement_question" in grade(job, {}, {"arrangements": ["remote"]})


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


@pytest.mark.parametrize(
    "description,profile,expected",
    [
        ("Minimum qualifications: 18 months with Redis.", {"tool_years": {"Redis": 2}}, "eligible"),
        ("At least two full years with PySpark required.", {"skills": ["PySpark"]}, "clarify"),
        ("Three years in production with Docker required.", {"tool_years": {"Docker": 2}}, "unsuitable"),
        ("Two years in production with Docker required.", {"tool_years": {"Docker": 2}}, "clarify"),
        ("Two years with Docker required.", {"professional_tool_years": {"Docker": 2}}, "eligible"),
        ("Must know Git or Linux.", {"tool_years": {"Git": 0, "Linux": 0}}, "unsuitable"),
        ("Must know Git or Linux.", {"tool_years": {"Git": 0, "Linux": None}}, "clarify"),
        ("Required skills: Go. Azure would be useful.", {"skills": ["Go"]}, "eligible"),
        ("We require Kubernetes.", {"tool_years": {"Kubernetes": 0}}, "unsuitable"),
        ("Three years of experience with Scala required.", {"years_professional": 6}, "clarify"),
        ("Must have three years using cassandra.", {"years_professional": 6}, "clarify"),
        ("Must have experience using Elm.", {"years_professional": 6}, "clarify"),
    ],
)
def test_tenure_and_skill_evidence(description, profile, expected):
    assert grade(posting(description), profile, {})["decision"] == expected


def test_tool_duration_cannot_replace_equal_professional_minimum():
    job = posting("Two years working with Linux required.", required_years=2)
    profile = {"tool_years": {"Linux": 4}, "years_professional": 1}
    assert grade(job, profile, {})["decision"] == "unsuitable"


def test_required_tool_without_a_minimum_needs_posting_details():
    job = posting("Develop reports.", required_tool_years={"Power BI": None})
    assert grade(job, {"tool_years": {"Power BI": 2}}, {})["decision"] == "insufficient"


@pytest.mark.parametrize(
    "description,profile,expected",
    [
        (
            "Build data products. Proficiency in an approved analytics platform is mandatory.",
            {"skills": ["SQL"]},
            "insufficient",
        ),
        ("Maintain services. Must hold a current nursing license.", {}, "clarify"),
        ("Build services. Bachelor's degree required.", {}, "clarify"),
        ("Build services. Bachelor's degree preferred.", {}, "eligible"),
        ("Required skills: Elixir and SQL.", {"skills": ["SQL"]}, "clarify"),
        ("Required skills: SQL and either Ruby or Java.", {"skills": ["SQL"]}, "clarify"),
        ("Required skills: SQL and either Ruby or Java.", {"skills": ["SQL", "Java"]}, "eligible"),
        (
            "Require 2 years with SQL and either Ruby or Java.",
            {"tool_years": {"SQL": 2, "Java": 2}},
            "eligible",
        ),
        ("Require 2 years with SQL and either Ruby or Java.", {"tool_years": {"SQL": 2}}, "clarify"),
        ("2 years with SQL or 3 years with Go required.", {"tool_years": {"Go": 3}}, "eligible"),
        (
            "2 years with SQL or 3 years with Go required.",
            {"tool_years": {"Go": 1, "SQL": 1}},
            "unsuitable",
        ),
        ("Experience with either Go or Java is required.", {"skills": ["Go"]}, "eligible"),
        ("Must know SQL and Python or equivalent.", {"skills": ["SQL"]}, "clarify"),
    ],
)
def test_required_evidence_and_alternatives(description, profile, expected):
    assert grade(posting(description), profile, {})["decision"] == expected


@pytest.mark.parametrize(
    "description,profile,expected",
    [
        ("Work remotely in selected countries.", {"country": "US"}, "insufficient"),
        ("Work remotely in countries where we are registered.", {"country": "US"}, "insufficient"),
        ("Must reside in the United States.", {"country": "CA"}, "unsuitable"),
        ("Must reside in Canada.", {"country": "CA"}, "eligible"),
        ("Must reside in California.", {"state": "CA"}, "eligible"),
        ("Must live in Austin, TX.", {"state": "TX"}, "clarify"),
        ("Must live in Austin, TX.", {"location": "Dallas, TX"}, "unsuitable"),
        ("Must live in Austin, TX.", {"location": "Austin, TX"}, "eligible"),
        ("Must reside in Texas.", {}, "clarify"),
    ],
)
def test_remote_scope_uses_actual_residence(description, profile, expected):
    job = posting("Build services. " + description, arrangement="remote")
    assert grade(job, profile, {})["decision"] == expected


def test_desired_city_does_not_establish_remote_residence():
    job = posting("Must be based in Boise, ID.", arrangement="remote")
    assert grade(job, {"state": "ID"}, {"locations": ["Boise, ID"]})["decision"] == "clarify"


@pytest.mark.parametrize(
    "description,profile,expected",
    [
        ("Only candidates already authorized for employment in the US may apply.", {}, "clarify"),
        (
            "Applicants must currently be authorized to work in Canada.",
            {"authorized": False},
            "unsuitable",
        ),
        ("Must work without present or future sponsorship.", {"authorized": True}, "clarify"),
        (
            "You may not require visa sponsorship now or in the future.",
            {"needs_sponsorship": True},
            "unsuitable",
        ),
        (
            "We are not able to provide immigration sponsorship.",
            {"needs_sponsorship": True},
            "unsuitable",
        ),
        ("We do not offer visa sponsorship.", {"authorized": True}, "clarify"),
        ("Visa sponsorship will not be provided.", {"authorized": True}, "clarify"),
        ("We can sponsor work visas.", {"needs_sponsorship": True}, "eligible"),
    ],
)
def test_current_authorization_and_denied_sponsorship(description, profile, expected):
    assert grade(posting("Build services. " + description), profile, {})["decision"] == expected


@pytest.mark.parametrize(
    "description,profile,expected",
    [
        ("Must have current Secret clearance.", {"clearance": "eligible to obtain Secret"}, "clarify"),
        ("Must have current Secret clearance.", {"clearance": "Secret pending"}, "clarify"),
        ("Must be able to obtain a security clearance.", {"can_obtain_clearance": True}, "insufficient"),
        (
            "Must hold an active Secret clearance and be able to obtain and maintain Top Secret clearance.",
            {"clearance": "none", "can_obtain_clearance": True},
            "unsuitable",
        ),
        (
            "Must hold an active Secret clearance and be able to obtain Top Secret clearance.",
            {"clearance": "Secret", "can_obtain_clearance": True},
            "eligible",
        ),
        (
            "Must hold an active Secret clearance and be able to obtain Top Secret clearance.",
            {"clearance": "Secret"},
            "clarify",
        ),
        (
            "Must have an active Secret clearance or be eligible to obtain one.",
            {"clearance": "none", "can_obtain_clearance": True},
            "eligible",
        ),
        ("We do not currently offer sponsorship.", {"authorized": True}, "clarify"),
    ],
)
def test_clearance_evidence_and_authorization_wording(description, profile, expected):
    assert grade(posting(description), profile, {})["decision"] == expected


def test_negative_clearance_flag_conflicts_with_active_requirement():
    job = posting("An active Secret clearance is required.", clearance_required=False)
    assert grade(job, {"clearance": "Secret"}, {})["decision"] == "clarify"


@pytest.mark.parametrize(
    "description,expected",
    [
        ("Must have three years of Scala.", "clarify"),
        ("Must have 3 years of machine learning experience.", "clarify"),
        ("Must have 3 years of professional software development experience.", "eligible"),
        ("Must have three years of experience in data science.", "clarify"),
        ("Must have three years of experience with one of our approved tools.", "insufficient"),
        ("Requires at least one of Java, Ruby, Python.", "eligible"),
        ("Must know Haskell.", "clarify"),
        ("We have 15 years of experience growing our business. Build user interfaces.", "eligible"),
        ("Bachelor's degree or 3 years of professional experience required.", "eligible"),
        ("3 years of professional experience or a bachelor's degree required.", "eligible"),
        ("Bachelor's degree and 3 years of professional experience required.", "clarify"),
    ],
)
def test_general_years_only_prove_unscoped_requirements(description, expected):
    profile = {"years_professional": 5, "skills": ["Python"]}
    assert grade(posting(description), profile, {})["decision"] == expected


@pytest.mark.parametrize(
    "description,expected",
    [
        ("Python is required, Redis preferred.", "eligible"),
        ("Python is preferred, Redis required.", "clarify"),
        ("Required: Python, SQL, and Elixir.", "clarify"),
        ("Elixir required.", "clarify"),
        ("We require proficiency in elixir.", "clarify"),
        ("Required skills: to be determined.", "insufficient"),
        ("Candidates must be authorized to work without employer sponsorship.", "clarify"),
        ("Must reside in Atlanta, GA or Raleigh, NC.", "eligible"),
        ("Must reside in Atlanta, GA or Miami, FL.", "unsuitable"),
        ("Must have 2 years of professional experience and knowledge of Python.", "eligible"),
    ],
)
def test_separate_requirements_and_preferred_terms(description, expected):
    profile = {
        "years_professional": 4,
        "skills": ["Python", "SQL"],
        "authorized": True,
        "location": "Raleigh, NC",
    }
    assert grade(posting("Build data products. " + description), profile, {})["decision"] == expected


def test_skill_marker_does_not_erase_an_earlier_requirement():
    job = posting("We require SQL and knowledge of Docker.")
    assert grade(job, {"skills": ["Docker"]}, {})["decision"] == "clarify"


def test_preferred_warehouse_does_not_replace_required_production_skills_or_years():
    job = posting(
        "Role overview\nOur team owns Snowflake.\n"
        "What you'll do\nBuild and test dbt models in Snowflake.\n"
        "Define what sources need to contain and load them into Snowflake.\n"
        "What you have\n5+ years in data engineering, analytics engineering or a related role.\n"
        "Production experience with dbt and SQL in a cloud warehouse (Snowflake preferred)."
    )
    profile = {"years_professional": 5, "production_tool_years": {"dbt": 1, "SQL": 2}}
    assert grade(job, profile, {}, guided=True)["decision"] == "eligible"
    assert grade(job, {**profile, "years_professional": 4}, {})["decision"] == "unsuitable"
    result = grade(job, {"years_professional": 5}, {}, guided=True)
    assert result["decision"] == "clarify"
    assert result["fit_questions"] == result["confirmable"] == result["questions"]
    assert len(result["questions"]) == 2
    assert all("snowflake" not in question.lower() for question in result["questions"])
    assert grade({**job, "required_skills": ["Snowflake"]}, profile, {})["decision"] == "clarify"


def test_parenthetical_preference_preserves_explicit_requirements_elsewhere():
    job = posting(
        "Must have 3 years of SQL experience (Snowflake preferred). "
        "Prior experience with Snowflake is required."
    )
    assert grade(job, {"tool_years": {"SQL": 2, "Snowflake": 4}}, {})["decision"] == "unsuitable"
    assert grade(job, {"tool_years": {"SQL": 3}}, {})["decision"] == "clarify"
    job = posting("Candidates need to know SQL (Snowflake preferred).")
    assert grade(job, {"skills": ["SQL"]}, {})["decision"] == "eligible"
    assert grade(job, {}, {})["decision"] == "clarify"
    job = posting("Define what files need to contain and you must know SQL.")
    assert grade(job, {}, {})["decision"] == "clarify"


def test_guided_fit_questions_only_cover_unknown_experience_and_skills():
    job = posting("Must have 3 years of SQL experience. Docker required. Degree required.")
    result = grade(job, {}, {"arrangements": ["remote"]}, guided=True)
    assert len(result["fit_questions"]) == 2
    assert set(result["fit_questions"]) < set(result["confirmable"]) < set(result["questions"])
    assert all("sql" in item or "docker" in item for item in result["fit_questions"])
    assert grade(job, {"missing_skills": ["Docker"]}, {}, guided=True)["fit_questions"] == []
    assert "fit_questions" not in grade(job, {}, {})


def test_unknown_required_skill_does_not_inherit_general_coding_tenure():
    job = posting("Three years of experience in data engineering required.")
    assert grade(job, {"years_coding": 5}, {})["decision"] == "clarify"
