"""Rank a posting against saved evidence and private search rules."""

import re
from dataclasses import dataclass, field
from math import isfinite

from .requirements import (
    AVAILABILITY,
    CREDENTIAL_ALTERNATIVE,
    PEOPLE_MANAGEMENT,
    STANDARD,
    UNDECIDED,
    UNSPECIFIED_TOOL,
    YEARS,
    Clause,
    Experience,
    base_salaries,
    clauses,
    contains,
    evidence_subjects,
    experience_requirements,
    language_requirement,
    listed_skills,
    mentioned_tools,
    missing_qualification,
    normalized,
    scoped_tool_use,
    tenure_mentions,
    tool_groups,
    tool_key,
)
from .role_context import Employment, duty_matches, employment_history, role_name, title_matches


@dataclass
class Grade:
    confirmed: frozenset[str] = frozenset()
    guided: bool = False
    arrangement_question: str | None = None
    confirmable: list[str] = field(default_factory=list)
    fit_questions: dict[str, str] = field(default_factory=dict)
    unsuitable: list[str] = field(default_factory=list)
    clarify: list[str] = field(default_factory=list)
    insufficient: list[str] = field(default_factory=list)
    supported: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    score: int = 55

    def ask(self, decision: str, reason: str, question: str) -> None:
        getattr(self, decision).append(reason)
        self.questions.append(question)

    def ask_owner(self, reason: str, question: str, *, fit: str = "") -> None:
        if question in self.confirmed:
            self.supported.append("The candidate supplied evidence specific to this opening.")
            return
        self.ask("clarify", reason, question)
        self.confirmable.append(question)
        if fit and self.guided:
            self.fit_questions[question] = fit

    def result(self) -> dict:
        decision, ceiling = next(
            (
                (name, cap)
                for name, cap in (("unsuitable", 25), ("clarify", 74), ("insufficient", 59))
                if getattr(self, name)
            ),
            ("eligible", 100),
        )
        result = {
            "decision": decision,
            "score": min(ceiling, max(0, self.score)),
            "reasons": list(
                dict.fromkeys(self.unsuitable + self.clarify + self.insufficient + self.supported)
            ),
            "questions": [] if decision == "unsuitable" else list(dict.fromkeys(self.questions)),
            "confirmable": [] if decision == "unsuitable" else list(dict.fromkeys(self.confirmable)),
            **({"arrangement_question": self.arrangement_question} if self.arrangement_question else {}),
        }
        if self.guided:
            gaps = {} if decision == "unsuitable" else self.fit_questions
            result["fit_questions"] = list(gaps)
            result["fit_gaps"] = list(dict.fromkeys(gaps.values()))
        return result


def _text(data: dict, key: str) -> str:
    value = data.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{key} must be text")
    return value.strip()


def _strings(data: dict, key: str) -> list[str]:
    value = data.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not item.strip() for item in value
    ):
        raise ValueError(f"{key} must be a list of nonempty strings")
    return [item.strip() for item in value]


def _number(value: object, key: str) -> float | None:
    if value is None:
        return None
    if type(value) not in (int, float) or value < 0 or not isfinite(value):
        raise ValueError(f"{key} must be a finite nonnegative number")
    return value


def _flag(data: dict, key: str) -> bool | None:
    value = data.get(key)
    if value is not None and type(value) is not bool:
        raise ValueError(f"{key} must be a boolean")
    return value


def _company(text: str) -> str:
    text = re.sub(r"[^\w\s]", " ", normalized(text))
    return re.sub(r"\s+(?:inc|llc|corporation|corp|ltd|limited)\s*$", "", text).strip()


def _role_fit(grade: Grade, title: str, posting: list[Clause], preferences: dict) -> None:
    def words(value: str) -> str:
        return normalized(re.sub(r"[^\w+#]+", " ", value))

    heading = words(title)
    for phrase in _strings(preferences, "excluded_title_terms"):
        if (term := words(phrase)) and contains(heading, term):
            grade.unsuitable.append(f"The title contains an excluded term ({term}).")
            return
    roles = [role_name(role) for role in _strings(preferences, "roles")]
    title = role_name(title)
    if not roles or not title:
        return
    for index, role in enumerate(roles):
        direct = title_matches(title, role)
        if direct or duty_matches(title, role, posting):
            grade.score += max(12, 25 - 3 * index)
            evidence = "title matches" if direct else "specialty and duties match"
            grade.supported.append(f"The posted {evidence} the target role of {role}.")
            return
    if re.fullmatch(
        r"(?:(?:senior|junior|associate|software) )*engineer(?: (?:associate|[ivx]+|\d+))?", title
    ):
        grade.ask(
            "insufficient",
            "The general title and posted duties do not establish a target specialty.",
            "Which team and primary responsibilities are assigned to this role?",
        )
    else:
        grade.unsuitable.append("The posted title falls outside the configured roles.")


def _salary_fit(grade: Grade, job: dict, posting: list[Clause], preferences: dict) -> None:
    floor = _number(preferences.get("min_salary"), "min_salary")
    low, high = (_number(job.get(key), key) for key in ("salary_min", "salary_max"))
    if low is not None and high is not None and low > high:
        grade.ask(
            "insufficient",
            "The posted salary endpoints disagree.",
            "What is the corrected base salary range?",
        )
        return
    if not floor:
        return
    bands = base_salaries(posting)
    if low is not None or high is not None:
        bands.append((low, high))
    under = [upper for _, upper in bands if upper is not None and upper < floor]
    sufficient = any((upper if upper is not None else lower or 0) >= floor for lower, upper in bands)
    if under and sufficient:
        grade.ask(
            "clarify",
            "Published salary ranges disagree about the minimum pay target.",
            "Which base salary range applies to this position?",
        )
    elif under:
        grade.unsuitable.append(
            f"The published base salary ceiling of ${max(under):,.0f} is below the ${floor:,.0f} minimum."
        )
    elif sufficient:
        grade.supported.append("The published base salary can meet the configured minimum.")
    elif not _flag(preferences, "apply_with_missing_terms"):
        grade.ask(
            "insufficient",
            "Annual USD base pay at the configured minimum is unconfirmed.",
            "What annual USD base pay does the employer offer?",
        )


_ARRANGEMENTS = {
    "remote": r"\b(?:fully remote(?:ly)?|remote(?:ly|[- ]first)?|work from home|home[- ]based|work from anywhere)\b",
    "onsite": r"\b(?:on[- ]?site|in[- ]office|in[- ]person)\b",
    "hybrid": r"\bhybrid\b",
}
_REQUIRED_OFFICE = re.compile(
    r"\b(?:(?:must|required to|expected to|need to) (?:be (?:able|willing) to )?"
    r"(?:relocate|commute|work (?:on[- ]?site|in[- ]office|in[- ]person|(?:in|from) (?:the|our) office)|"
    r"(?:be|come) in (?:the|our) office)|(?:relocation|office attendance|on[- ]?site work) (?:is )?required)\b",
    re.I,
)
_REGULAR_OFFICE = re.compile(
    r"\b(?:we (?:expect|require) (?:\w+ ){1,3}to|must|required to|expected to|need to) "
    r"meet (?:regularly in[- ]person|in[- ]person regularly) (?:in|at) (?:[\w'-]+ ){0,8}offices?\b",
    re.I,
)
_NO_REMOTE = re.compile(
    r"\b(?:no remote(?: work)?|no option to work remotely|"
    r"remote work (?:is )?not (?:available|offered|allowed)|not a remote)\b",
    re.I,
)
_PARTIAL_WEEK = re.compile(
    r"\b(?:(?:rest of|part of|(?:one|two|three|four|[1-4]) days? (?:a|per|each|every)) (?:the )?week|"
    r"(?:other|remaining) (?:\w+ )?days?|on (?:mon|tues|wednes|thurs|fri)days?)\b",
    re.I,
)
_RESIDENCE = re.compile(
    r"\b(?:must (?:(?:already|currently) )?(?:live|reside|be (?:based|located)|be (?:[\w.-]+ )?\w+-based)|"
    r"work from anywhere|(?:remote(?:ly)?(?: (?:role|position|hires?|work))?|candidates?|applicants?) "
    r"(?:(?:is )?available )?(?:only|within|in|from|worldwide|must (?:be )?(?:in|from|within))|"
    r"(?:eligible|hiring) (?:states|locations)|"
    r"(?:hire|hiring) only (?:in|within)|(?:states?|residents?) (?:except|excluding)|"
    r"(?:limited|restricted|open) to (?:residents of|applicants in|candidates in)|"
    r"(?:hire|hires|hiring) anywhere in|"
    r"cannot hire in|must be (?:a )?resident of|only (?:to )?residents of|residency (?:required )?in)\b",
    re.I,
)
_LIMITED_TERRITORY = re.compile(
    r"\b(?:(?:select(?:ed)?|eligible|approved|registered|supported|certain|some|a subset of|"
    r"a limited number of) (?:(?:US|United States) )?(?:states?|countries)|"
    r"(?:states?|countries) (?:where|in which) we)\b",
    re.I,
)
_EXCLUSION = re.compile(r"\b(except|excluding|cannot hire in|not available in)\b", re.I)
_RADIUS = re.compile(
    r"\bwithin (?:a )?\d+(?:\.\d+)?[ -]*(?:miles?|mi|kilomet(?:er|re)s?|km|minutes?)"
    r"(?: radius)? (?:of|from) ([\w .'-]+?)(?:,|[.]?$)",
    re.I,
)
_COUNTRIES = {
    "united states": r"(?i:\bunited states(?: of america)?\b|\busa\b|(?<!\w)u\.s\.(?!\w))|(?<!\w)US(?!\w)",
    "canada": r"\bcanada\b",
    "united kingdom": r"\b(?:united kingdom|uk|england|scotland|wales)\b",
    "europe": r"\b(?:europe|eu|emea)\b",
    "north america": r"\b(?:north america|namer)\b",
    "india": r"\bindia\b",
    "australia": r"\baustralia\b",
    "germany": r"\bgermany\b",
    "france": r"\bfrance\b",
    "spain": r"\bspain\b",
    "ireland": r"\bireland\b",
    "mexico": r"\bmexico\b",
    "brazil": r"\bbrazil\b",
    "japan": r"\bjapan\b",
    "singapore": r"\bsingapore\b",
    "new zealand": r"\bnew zealand\b",
}
_REGIONS = {
    "north america": {"united states", "canada", "mexico"},
    "europe": {"united kingdom", "germany", "france", "spain", "ireland"},
}
_COUNTRY_CODES = {
    "US": "united states",
    "CA": "canada",
    "GB": "united kingdom",
    "IN": "india",
    "AU": "australia",
    "DE": "germany",
    "FR": "france",
    "ES": "spain",
    "IE": "ireland",
    "MX": "mexico",
    "BR": "brazil",
    "JP": "japan",
    "SG": "singapore",
    "NZ": "new zealand",
}
_US_STATES = dict(
    zip(
        "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split(),
        (
            "alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|district of columbia|florida|georgia|hawaii|idaho|illinois|indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|mississippi|missouri|montana|nebraska|nevada|new hampshire|new jersey|new mexico|new york|north carolina|north dakota|ohio|oklahoma|oregon|pennsylvania|rhode island|south carolina|south dakota|tennessee|texas|utah|vermont|virginia|washington|west virginia|wisconsin|wyoming"
        ).split("|"),
        strict=True,
    )
)
_US_ZONES = {
    "eastern": "CT DE DC GA ME MD MA NH NJ NY NC OH PA RI SC VT VA WV",
    "central": "AL AR IL IA LA MN MS MO OK WI",
    "mountain": "AZ CO MT NM UT WY",
    "pacific": "CA WA",
}


def _zone_fit(grade: Grade, scope: str, states: set[str]) -> None:
    if not re.search(r"\btime zones?\b", scope, re.I):
        return
    zones = {zone for zone in _US_ZONES if contains(scope, zone)}
    if not zones:
        return
    known = {
        zone
        for zone, codes in _US_ZONES.items()
        if any(_US_STATES[code] in states for code in codes.split())
    }
    if len(known) != 1:
        grade.ask_owner(
            "Residence in an eligible time zone is unconfirmed.",
            f"Does your residence meet the time zone requirement? {scope}",
        )
    elif known.isdisjoint(zones):
        grade.unsuitable.append("The confirmed residence is outside the required time zones.")


def _regions(text: str) -> set[str]:
    found = {
        name
        for name, pattern in _COUNTRIES.items()
        if re.search(pattern, text, 0 if name == "united states" else re.I)
    }
    if contains(text, "new mexico") and len(re.findall(r"\bmexico\b", text, re.I)) == 1:
        found.discard("mexico")
    return found


def _states(text: str) -> set[str]:
    found = {
        name
        for code, name in _US_STATES.items()
        if contains(text, name) or re.search(rf"(?<!\w){code}(?!\w)", text)
    }
    if "west virginia" in found and len(re.findall(r"\bvirginia\b", text, re.I)) == 1:
        found.discard("virginia")
    return found


def _covers(scope: set[str], candidate: set[str]) -> bool:
    return bool(candidate & scope or any(candidate & _REGIONS.get(place, set()) for place in scope))


def _arrangements(text: str) -> set[str]:
    if _NO_REMOTE.search(text):
        text = re.sub(_ARRANGEMENTS["remote"], "", text, flags=re.I)
    modes = {mode for mode, pattern in _ARRANGEMENTS.items() if re.search(pattern, text, re.I)}
    if "hybrid" in modes and " or " not in text.casefold():
        return {"hybrid"}
    return modes


def _territory_fit(
    grade: Grade,
    scope: str,
    profile: dict,
    desired: list[str],
    *,
    residence: bool,
) -> None:
    if re.search(r"\b(?:worldwide|global|anywhere)\b", scope, re.I) and not re.search(
        r"\b(?:except|outside|only|excluding|within|anywhere in)\b", scope, re.I
    ):
        return
    parts = _EXCLUSION.split(scope, maxsplit=1)
    head, separator, excluded = parts if len(parts) == 3 else (scope, "", "")
    job_regions, job_states = _regions(head), _states(head)
    if job_states and not job_regions:
        job_regions = {"united states"}
    location = _text(profile, "location")
    country = _text(profile, "country")
    candidate_regions = _regions(_COUNTRY_CODES.get(country.upper(), country)) or _regions(location)
    candidate_states = _states(location) | _states(_text(profile, "state"))
    candidate_regions |= {"united states"} if candidate_states and not candidate_regions else set()
    desired_regions = set().union(*(_regions(text) for text in desired))
    desired_states = set().union(*(_states(text) for text in desired))
    if desired_states and not desired_regions:
        desired_regions = {"united states"}
    if residence:
        _zone_fit(grade, head, candidate_states)
        cities = [
            city
            for city, code in re.findall(
                r"\b(?:live in|reside in|based in|located in|or) ([\w .'-]+),\s*([A-Z]{2})\b", head, re.I
            )
            if code.upper() in _US_STATES
        ]
        if candidate_regions and job_regions and not _covers(job_regions, candidate_regions):
            grade.unsuitable.append(
                f"The confirmed residence is outside the posting’s geographic scope ({scope})."
            )
        elif (
            job_states
            and candidate_states
            and not candidate_states & job_states
            and (not job_regions - {"united states"} or candidate_regions == {"united states"})
        ):
            grade.unsuitable.append(
                f"The confirmed state is outside the posting’s geographic scope ({scope})."
            )
        elif separator and (
            _covers(_regions(excluded), candidate_regions) or candidate_states & _states(excluded)
        ):
            grade.unsuitable.append(f"The posting excludes the confirmed residence ({scope}).")
        elif (radius := _RADIUS.search(head)) and not contains(location, radius[1]):
            grade.ask_owner(
                f"Residence inside the required radius is unconfirmed ({scope}).",
                f"Is your residence within the required distance? {scope}",
            )
        elif cities and not any(contains(location, city) for city in cities):
            if (
                not location
                or normalized(location) in candidate_states | candidate_regions
                or location in _US_STATES
            ):
                grade.ask(
                    "clarify",
                    f"The employer requires residence in {' or '.join(cities)}.",
                    "What is the candidate’s current city?",
                )
            else:
                grade.unsuitable.append(
                    f"The confirmed city is outside the posting’s geographic scope ({scope})."
                )
        elif (
            job_regions
            and not candidate_regions
            or job_states
            and not candidate_states
            or _states(excluded)
            and not candidate_states
        ):
            grade.ask(
                "clarify",
                f"The posting limits where remote applicants may live ({scope}).",
                "What is the candidate’s current work location?",
            )
    if (
        desired_regions
        and job_regions
        and not (_covers(job_regions, desired_regions) or _covers(desired_regions, job_regions))
    ):
        grade.unsuitable.append(
            f"The posting’s geographic scope is outside the configured locations ({scope})."
        )
    elif desired_states and job_states and not desired_states & job_states:
        grade.unsuitable.append(f"The posting’s state is outside the configured locations ({scope}).")


def _remote_scope_fit(
    grade: Grade, scopes: list[str], profile: dict, desired: list[str], allow_missing: bool | None
) -> None:
    regions: set[str] = set()
    states: set[str] = set()
    worldwide = False
    for scope in scopes:
        included = _EXCLUSION.split(scope, maxsplit=1)[0]
        countries, local = _regions(included), _states(included)
        if _LIMITED_TERRITORY.search(scope) and not (
            countries if "countries" in scope.casefold() else local
        ):
            grade.ask(
                "insufficient",
                "The employer limits remote hiring without naming the eligible locations.",
                "Where can the employer hire remote workers?",
            )
        if local and not countries:
            countries = {"united states"}
        expanded = set().union(*(_REGIONS.get(place, {place}) for place in countries))
        if (regions and expanded and regions.isdisjoint(expanded)) or (
            states and local and states.isdisjoint(local)
        ):
            grade.ask(
                "insufficient",
                "The listing gives conflicting remote hiring locations.",
                "Which hiring locations apply to this role?",
            )
            return
        if expanded:
            regions = regions & expanded if regions else expanded
        if local:
            states = states & local if states else local
        worldwide |= bool(re.search(r"\b(?:worldwide|global|anywhere)\b", included, re.I))
    for scope in scopes:
        _territory_fit(grade, scope, profile, desired, residence=True)
    if desired and not (allow_missing or regions or worldwide):
        grade.ask(
            "insufficient",
            "Remote work does not establish where the employer can hire.",
            "Which locations are eligible for remote work?",
        )


def _location_fit(
    grade: Grade, job: dict, posting: list[Clause], profile: dict, preferences: dict
) -> None:
    desired = _strings(preferences, "locations")
    modes = [normalized(item) for item in _strings(preferences, "arrangements")]
    if set(modes) - _ARRANGEMENTS.keys():
        raise ValueError("Unrecognized work arrangement preference")
    location = _text(job, "location")
    structured = normalized(_text(job, "arrangement"))
    if structured and structured not in (*_ARRANGEMENTS, "unknown", "unspecified"):
        raise ValueError("Unrecognized posted work arrangement")
    location_modes = _arrangements(location)
    descriptions = []
    pending_office = False
    for clause in posting:
        if clause.priority == "preferred":
            continue
        text = clause.text
        if UNDECIDED.search(text) and not re.search(
            r"\b(?:equipment|stipend|furniture|supplies|laptop|training)\b", text, re.I
        ):
            if re.search(r"\b(?:office|worksite|work location|job location)\b", text, re.I):
                pending_office = True
            if _arrangements(text) or re.search(r"\bwork arrangement\b", text, re.I):
                grade.ask(
                    "insufficient",
                    "The employer has not confirmed the work arrangement.",
                    "Which work arrangements will be available?",
                )
                continue
        if _NO_REMOTE.search(text):
            descriptions.append({"onsite", "hybrid"})
        elif _REGULAR_OFFICE.search(text):
            descriptions.append({"hybrid"} if _PARTIAL_WEEK.search(text) else {"onsite", "hybrid"})
        elif _REQUIRED_OFFICE.search(text):
            if _PARTIAL_WEEK.search(text):
                descriptions.append({"hybrid"})
            else:
                descriptions.append(_arrangements(text) - {"remote"} or {"onsite"})
        elif re.search(
            r"\b(?:fully remote(?:ly)?|remote[- ]first|(?:remote|hybrid) (?:role|position|schedule|work)|"
            r"(?:willingness|willing|required|expected) to be hybrid|"
            r"(?:in[- ]person|on[- ]?site) (?:role|position|job)|"
            r"(?:role|position|job|work arrangement|location) (?:is |can be |:\s*)?"
            r"(?:remote|on[- ]?site|in[- ]person|hybrid)|work from anywhere|work from home)\b",
            text,
            re.I,
        ):
            arrangements = _arrangements(text)
            if not _PARTIAL_WEEK.search(text):
                descriptions.append(arrangements)
            elif arrangements.intersection({"hybrid", "onsite"}):
                descriptions.append({"hybrid"})
    described = set.intersection(*descriptions) if descriptions else set()
    metadata = {structured} if structured in _ARRANGEMENTS else set()
    alternatives = bool(location_modes and re.search(r"\bor\s+(?:fully )?remote\b", location, re.I)) or (
        len(location_modes) > 1 and bool(re.search(r"\bor\b|/", location, re.I))
    )
    available = location_modes if alternatives else metadata or location_modes or described
    if (
        descriptions
        and not described
        or metadata
        and location_modes
        and not metadata & location_modes
        or described
        and available
        and not described & available
    ):
        grade.ask(
            "clarify",
            "The listing gives conflicting work arrangements.",
            "Which work arrangement and office attendance requirements apply?",
        )
    elif modes and available and not available.intersection(modes):
        grade.unsuitable.append(
            f"The posting requires {' or '.join(sorted(available))} work outside the configured arrangements."
        )
    elif modes and not available:
        grade.arrangement_question = "Is the role remote, hybrid, or onsite?"
        grade.ask(
            "insufficient",
            "The posting does not specify the work arrangement.",
            grade.arrangement_question,
        )
    elif modes:
        grade.score += max(1, 6 - min(modes.index(mode) for mode in available.intersection(modes)))
    remote = "remote" in available
    residence_clauses = [
        clause.text
        for clause in posting
        if clause.priority != "preferred"
        and (_RESIDENCE.search(clause.text) or _LIMITED_TERRITORY.search(clause.text))
    ]
    allow_missing = _flag(preferences, "apply_with_missing_terms")
    if remote:
        options = re.split(r"\s+/\s+|\s+or\s+", location, flags=re.I)
        country_remote = [
            option for option in options if "remote" in _arrangements(option) and _regions(option)
        ]
        if len(country_remote) == 1 and len(options) > 1 and not _states(country_remote[0]):
            residence_clauses.insert(0, country_remote[0])
        elif location and not alternatives:
            residence_clauses.insert(0, location)
        _remote_scope_fit(grade, residence_clauses, profile, desired, allow_missing)
        return
    if pending_office and not allow_missing:
        grade.ask(
            "insufficient",
            "The employer has not confirmed the assigned worksite.",
            "Which office will the candidate need to attend?",
        )
        return
    if location and not alternatives:
        _territory_fit(grade, location, profile, desired, residence=False)
    for scope in residence_clauses:
        _territory_fit(grade, scope, profile, desired, residence=True)
    if not desired:
        return
    unknown_location = not location or normalized(location) in {
        "unknown",
        "unspecified",
        "on-site",
        "onsite",
        "hybrid",
        "multiple locations",
    }
    broad = (
        normalized(location) in {*_US_STATES.values(), *_COUNTRIES, "us", "usa"}
        or location in _US_STATES
    )
    if unknown_location or (broad and not any(normalized(location) == normalized(v) for v in desired)):
        if allow_missing:
            return
        grade.ask(
            "insufficient",
            "The posting does not name the office location.",
            "Where is office attendance required?",
        )
    elif not any(
        contains(location, value)
        or contains(location, value.split(",")[0])
        or _covers(_regions(value), _regions(location))
        or _states(value) & _states(location)
        and "," not in value
        for value in desired
    ):
        grade.unsuitable.append(
            f"The listed office location is outside the configured locations ({location})."
        )


_SPONSOR_DENIED = re.compile(
    r"\b(?:without (?:requiring |the need for )?(?:(?:current|present|future|any|or) ){0,4}"
    r"(?:employer |visa |employment |immigration ){0,2}sponsorship|"
    r"no (?:visa |employment |immigration )?sponsorship|(?:not|cannot|unable to|does not|will not|won[’\']t) "
    r"(?:currently )?(?:(?:be )?able to )?(?:provide |offer |support |require |need )?(?:visa |employment |immigration )?sponsor(?:ship)?|"
    r"sponsorship (?:(?:is|will be|will) )?(?:not (?:be )?(?:available|offered|provided|supported)|unavailable))\b",
    re.I,
)
_SPONSOR_OFFERED = re.compile(
    r"\b(?:(?:visa |employment |immigration )?sponsorship (?:is )?(?:available|provided|offered|supported)|"
    r"(?:can|will|(?:are|is) able to) (?:provide |offer )?(?:visa |employment |immigration )?sponsor(?:ship)?|"
    r"we (?:offer|provide|support) (?:visa |employment |immigration )?sponsorship)\b",
    re.I,
)


def _authorization_fit(grade: Grade, job: dict, posting: list[Clause], profile: dict) -> None:
    authorized = _flag(profile, "authorized")
    citizenship = _flag(profile, "us_citizen")
    needs = _flag(profile, "needs_sponsorship")
    sponsor = _flag(job, "sponsorship")
    if sponsor is None:
        sponsor = _flag(job, "sponsorship_available")
    require_auth = _flag(job, "requires_authorization") or False
    require_citizen = _flag(job, "requires_us_citizenship")
    citizenship_waived = require_citizen is False
    policy = {sponsor} if sponsor is not None else set()
    for clause in posting:
        text = clause.text
        if re.search(
            r"\b(?:(?:US|United States) citizenship (?:is )?not (?:required|mandatory)|"
            r"(?:do(?:es)? not|never) require (?:US|United States) citizenship)\b",
            text,
            re.I,
        ):
            citizenship_waived = True
        if clause.priority == "preferred":
            continue
        alternative = re.search(
            r"\b(?:US|United States) citizens? or (?:be )?(?:legally )?authorized (?:to work|workers?)\b",
            text,
            re.I,
        )
        if alternative:
            if citizenship is True:
                continue
            if citizenship is None and authorized is not True:
                grade.ask(
                    "clarify",
                    "The employer accepts citizenship or work authorization.",
                    "Can the candidate confirm US citizenship or the stated work authorization?",
                )
                continue
            require_auth = True
        if _SPONSOR_DENIED.search(text):
            policy.add(False)
        elif _SPONSOR_OFFERED.search(text):
            policy.add(True)
        no_auth = re.search(
            r"\b(?:not|never|\w+n['’]t) (?:currently )?require\s+(?:(?:a|the|current|valid|legal|existing|US|United States) ){0,4}"
            r"(?:(?:work|employment) (?:authorization|permit)|right to work)\b",
            text,
            re.I,
        )
        if not no_auth and re.search(
            r"\b(?:(?:must |only (?:applicants|candidates) )(?:(?:currently|already|be|legally) ){0,3}"
            r"(?:work[- ]authorized|(?:authori[sz]ed|permitted|eligible) (?:to work|for (?:(?:US|United States) )?employment))|"
            r"(?:(?:work|employment) (?:authorization|permit)|right to work) (?:is )?(?:required|mandatory)|"
            r"(?:must (?:have|hold|possess)|requires?|need(?:s)? to have) "
            r"(?:(?:a|the|current|valid|legal|existing|US|United States) ){0,4}"
            r"(?:(?:work|employment) (?:authori[sz]ation|permit)|(?:authori[sz]ation|permission|right) to work))\b",
            text,
            re.I,
        ):
            require_auth = True
        citizen_rule = re.search(
            r"\b(?:must be (?:a )?(?:US|United States) citizens?|"
            r"(?:restricted|limited|open only) to (?:a )?(?:US|United States) citizens?|"
            r"only (?:US|United States) citizens? (?:may|can|are eligible|will be (?:considered|accepted))|"
            r"(?:requires?|must (?:have|hold|possess)) (?:US|United States) citizenship|"
            r"(?:US|United States) citizenship "
            r"(?:is )?(?:required|mandatory)|(?:US|United States) citizens only)\b",
            text,
            re.I,
        )
        if (
            citizen_rule
            and not alternative
            and not re.search(
                r"\b(?:not|never|does not|no longer)\s+$", text[: citizen_rule.start()], re.I
            )
        ):
            if re.match(r"\s*(?:,|or\b)", text[citizen_rule.end() :], re.I) and re.search(
                r"\b(?:or|residents?|visa holders?)\b", text[citizen_rule.end() :], re.I
            ):
                if citizenship is not True:
                    grade.ask(
                        "clarify",
                        "The posting lists an alternative to US citizenship.",
                        f"Does the candidate meet one of these conditions? {text}",
                    )
            else:
                require_citizen = True
    if len(policy) > 1 and needs is not False:
        grade.ask(
            "clarify",
            "The posting gives conflicting visa sponsorship terms.",
            "Does this employer offer sponsorship for this opening?",
        )
    elif policy == {False} and needs is True:
        grade.unsuitable.append("The posting rules out visa sponsorship and the profile requires it.")
    elif policy == {False} and needs is None and authorized is not False:
        grade.ask(
            "clarify",
            "The posting rules out visa sponsorship.",
            "Is work visa sponsorship needed now or later?",
        )
    elif needs is True and not policy:
        grade.ask(
            "insufficient",
            "The posting does not confirm visa sponsorship.",
            "Does this employer offer required visa sponsorship?",
        )
    if require_auth or policy == {False}:
        if authorized is False:
            grade.unsuitable.append("The posting requires work authorization the profile does not have.")
        elif authorized is None and not (policy == {False} and needs is True):
            grade.ask(
                "clarify",
                "The posting requires work authorization.",
                "Does the candidate have authorization to work for this employer?",
            )
    if require_citizen:
        if citizenship_waived and citizenship is not True:
            grade.ask(
                "clarify",
                "The listing gives conflicting citizenship requirements.",
                "Is US citizenship mandatory for this position?",
            )
        elif citizenship is False:
            grade.unsuitable.append(
                "The posting requires US citizenship and the profile explicitly says otherwise."
            )
        elif citizenship is None:
            grade.ask(
                "clarify", "The posting requires US citizenship.", "Is the candidate a US citizen?"
            )


_CLEARANCE_WORD = (
    r"(?:ts\s*/\s*sci|top secret(?:\s*(?:[/+]\s*|with )sci)?|secret|confidential|public trust|ts|sci)"
)
_CLEARANCE_LEVEL = {
    "none": 0,
    "confidential": 1,
    "secret": 2,
    "top secret": 3,
    "ts": 3,
    "public trust": 10,
}


def _clearance_level(text: str) -> int | None:
    if re.search(r"\b(?:no clearance|none|not required|no security clearance|n/?a)\b", text, re.I):
        return 0
    matches = re.findall(rf"\b({_CLEARANCE_WORD})\b", text, re.I)
    if not matches:
        return None
    levels = [_CLEARANCE_LEVEL.get(normalized(word), 4) for word in matches]
    return min(levels) if re.search(r"\bor\b", text, re.I) else max(levels)


def _clearance_value(clause: Clause, *, structured: bool = False) -> tuple[str, int | None] | None:
    text = clause.text
    if clause.priority == "preferred":
        return None
    if not structured and not re.search(r"\b(?:clearance|ts\s*/\s*sci|public trust)\b", text, re.I):
        return None
    if re.search(
        r"\b(?:cannot accept|(?:do|will) not accept|clearance (?:alone )?is (?:not sufficient|insufficient))\b",
        text,
        re.I,
    ):
        return ("unknown", None)
    level = _clearance_level(text)
    obtain = re.search(
        r"\b(?:ability|able|eligible|willing|eligibility) to (?:obtain|acquire|qualify for)|"
        r"\b(?:must|required to|need to) obtain\b",
        text,
        re.I,
    )
    if obtain:
        if re.fullmatch(r"\s*[:–-]\s*(?:none|n/?a|not required)\.?\s*", text[obtain.end() :], re.I):
            return None
        if (
            re.search(
                r"\b(?:and maintain|no (?:current|active)|not required|clearance required\s*:\s*none)\b",
                text,
                re.I,
            )
            or not re.search(r"\b(?:current|active|already)\b", text, re.I)
            or re.search(r"\bor\b", text, re.I)
        ):
            return ("obtain", _clearance_level(text[obtain.start() :]) or level or None)
    if level == 0 or re.search(
        r"\bclearance\s*(?:(?:required|requirement)\s*)?[:–-]\s*(?:no|none|n/?a)\b|"
        r"\b(?:no (?:active |current )?(?:(?:security|secret) )?clearance|"
        r"(?:not|never|\w+n['’]t) (?:currently )?require (?:an? )?(?:(?:active|current|valid|security) ){0,3}clearance|"
        r"clearance (?:is )?not (?:currently )?required)\b",
        text,
        re.I,
    ):
        return ("none", 0)
    if (
        level is not None
        or structured
        or re.search(r"\b(?:active|current|hold|valid|require[ds]?|must)\b", text, re.I)
    ):
        if normalized(text) in {"unknown", "unspecified", "unconfirmed"}:
            return ("unknown", None)
        return ("active", level)
    return None


def _holds_clearance(held: int | None, required: int | None) -> bool:
    return held is not None and (
        held == required == 10 or 0 < held < 10 and (required is None or held >= required)
    )


def _clearance_fit(grade: Grade, job: dict, posting: list[Clause], profile: dict) -> None:
    raw = _text(job, "clearance")
    required = job.get("clearance_required")
    if not raw and not isinstance(required, bool):
        raw = _text(job, "clearance_required")
    requirements = set()
    for clause in posting:
        if clause.priority == "preferred":
            continue
        parts = re.split(
            r"\band (?=(?:must )?(?:be (?:able|eligible) to |have the ability to )?obtain\b)",
            clause.text,
            flags=re.I,
        )
        for part in parts:
            if value := _clearance_value(Clause(part, clause.section)):
                requirements.add(value)
    if raw and (value := _clearance_value(Clause(raw), structured=True)) is not None:
        requirements.add(value)
    modes = {mode for mode, _ in requirements}
    if required is False:
        modes.add("none")
    elif required is True and "obtain" not in modes:
        modes.add("active")
    levels = {
        mode: {level for kind, level in requirements if kind == mode and level is not None}
        for mode in ("active", "obtain")
        if mode in modes
    }
    if {"none", "active"} <= modes or any(len(values) > 1 for values in levels.values()):
        grade.ask(
            "clarify",
            "The listing gives conflicting clearance requirements.",
            "What clearance level is required, and must it be active when applying?",
        )
        return
    if not levels:
        if modes == {"unknown"}:
            grade.ask(
                "insufficient",
                "The posting’s clearance requirement is unknown.",
                "What clearance does the posting require?",
            )
        return
    current = _text(profile, "clearance")
    held = _clearance_level(current)
    if re.search(r"\b(?:expired|inactive|lapsed|previous(?:ly)?|former)\b", current, re.I):
        held = 0
    elif re.search(
        r"\b(?:pending|eligible|eligibility|obtain|applied for|in progress)\b", current, re.I
    ):
        held = None
    for mode, values in levels.items():
        _check_clearance(grade, profile, held, mode, next(iter(values), None))


def _check_clearance(
    grade: Grade, profile: dict, held: int | None, mode: str, level: int | None
) -> None:
    if level is None and (mode == "obtain" or held):
        grade.ask(
            "insufficient",
            "The required clearance level is unspecified.",
            "Which clearance level does the employer require?",
        )
        if mode == "obtain" and not held:
            if _flag(profile, "can_obtain_clearance") is False:
                grade.unsuitable.append("The profile rules out obtaining the required clearance.")
            elif profile.get("can_obtain_clearance") is None:
                grade.ask(
                    "clarify",
                    "The profile does not establish eligibility to obtain a clearance.",
                    "Can the candidate obtain the required clearance?",
                )
    elif _holds_clearance(held, level):
        grade.supported.append("The saved clearance meets the posting’s clearance requirement.")
    elif mode == "active":
        if held is None:
            grade.ask(
                "clarify",
                "The posting requires a current clearance.",
                "What security clearance is currently active?",
            )
        else:
            grade.unsuitable.append(
                "The saved current clearance does not meet the posting’s requirement."
            )
    else:
        can_obtain = _flag(profile, "can_obtain_clearance")
        if can_obtain is False:
            grade.unsuitable.append(
                "The posting requires eligibility to obtain a clearance that the profile does not support."
            )
        elif can_obtain is None:
            grade.ask(
                "clarify",
                "The posting accepts eligibility to obtain the required clearance.",
                "Can the candidate obtain the required clearance?",
            )
        else:
            grade.supported.append("The profile confirms eligibility to obtain the required clearance.")


def _tenure_map(data: dict, key: str) -> dict[str, float | None]:
    value = data.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict) or any(
        not isinstance(item, str) or not item.strip() for item in value
    ):
        raise ValueError(f"{key} must map skill names to years")
    return {tool_key(item): _number(years, key) for item, years in value.items()}


def _experience_fit(
    grade: Grade,
    job: dict,
    posting: list[Clause],
    profile: dict,
    preferences: dict,
    skills: set[str],
    history: list[Employment],
) -> None:
    professional = _number(profile.get("years_professional"), "years_professional")
    coding = _number(profile.get("years_coding"), "years_coding")
    tools = _tenure_map(profile, "tool_years")
    professional_tools = _tenure_map(profile, "professional_tool_years")
    production_tools = _tenure_map(profile, "production_tool_years")
    gaps = {tool_key(skill) for skill in _strings(profile, "missing_skills")}
    experience_limit = _number(preferences.get("max_required_years"), "max_required_years")
    requirements = [
        item
        for clause in posting
        for item in experience_requirements(clause, skills | tools.keys() | gaps)
    ]
    for key, scope in (
        ("required_years", "professional"),
        ("required_professional_years", "professional"),
        ("required_coding_years", "coding"),
        ("preferred_years", "general"),
    ):
        years = _number(job.get(key), key)
        if years is not None:
            requirements.append(Experience(years, scope, preferred=key == "preferred_years"))
    for tool, years in _tenure_map(job, "required_tool_years").items():
        if years is None:
            grade.ask(
                "insufficient",
                f"The posting does not specify the minimum experience with {tool}.",
                f"How many years of experience with {tool} are required?",
            )
        else:
            requirements.append(Experience(years, "general", (tool,)))
    general = professional if professional is not None else coding

    def meets_tool_minimum(tool: str, years: float, scope: str) -> bool | None:
        total = tools.get(tool)
        paid = professional_tools.get(tool)
        live = production_tools.get(tool)
        if tool in gaps or (total is not None and total < years):
            return False
        if scope == "production":
            if paid is not None and paid < years:
                return False
            return None if live is None else live >= years
        if total is None and paid is None and live is None:
            return True if any(entry.establishes(tool, years) for entry in history) else None
        evidence = paid if scope == "professional" or total is None else total
        if evidence is None:
            return True if live is not None and live >= years else None
        return evidence >= years

    def assess(requirement: Experience) -> tuple[str, bool | None]:
        years = requirement.years
        duration = f"{years:g} {'year' if years == 1 else 'years'}"
        scope = requirement.scope
        if requirement.tools:
            options = " or " if requirement.any_tool else " and "
            names = options.join(requirement.tools)
            context = scope + " " if scope in {"professional", "production"} else ""
            label = f"{duration} of {context}{names} experience"
            statuses = [meets_tool_minimum(tool, years, scope) for tool in requirement.tools]
        else:
            label = f"{duration} of {'' if scope == 'general' else scope + ' '}experience"
            value = {
                "general": general,
                "professional": professional,
                "coding": coding,
                "production": None,
            }[scope]
            statuses = [None if value is None else value >= years]
        if requirement.any_tool:
            supported = True if True in statuses else None if None in statuses else False
        else:
            supported = False if False in statuses else None if None in statuses else True
        if (
            experience_limit is not None
            and scope != "coding"
            and years > experience_limit
            and not requirement.alternative
            and not requirement.preferred
        ):
            return f"{label} (above the {experience_limit:g}-year search limit)", False
        if requirement.alternative and not supported:
            return f"{label} or equivalent evidence", None
        return label, supported

    groups: list[list[Experience]] = []
    for item in requirements:
        if item.or_previous and groups:
            groups[-1].append(item)
        else:
            groups.append([item])
    for group in dict.fromkeys(tuple(group) for group in groups):
        if any(not item.years for item in group):
            continue
        outcomes = [assess(item) for item in group]
        label = " or ".join(name for name, _ in outcomes)
        if any(status for _, status in outcomes):
            grade.score += 3
            if not group[0].preferred:
                grade.supported.append(f"The saved evidence meets the requirement for {label}.")
        elif group[0].preferred:
            continue
        elif all(status is False for _, status in outcomes):
            grade.unsuitable.append(
                f"The posting requires {label}, outside the saved experience or search limits."
            )
        elif grade.guided or all(item.scope == "production" and not item.tools for item in group):
            grade.ask_owner(
                f"The profile does not establish the required {label}.",
                f"Can the candidate confirm {label}?",
                fit="" if any(item.alternative for item in group) else label,
            )
        else:
            grade.ask(
                "clarify",
                f"The profile does not establish the required {label}.",
                f"Can the candidate confirm {label}?",
            )


def _personal_terms(grade: Grade, text: str, history: list[Employment]) -> None:
    if re.search(
        r"\b(?:submit|include|provide|present|show|supply|attach|upload)\b[^.;]{0,90}"
        r"\b(?:publications?|published|papers?|portfolios?|samples?|references?|transcripts?|"
        r"patents?|proof|evidence)\b",
        text,
        re.I,
    ):
        grade.ask_owner(
            "The employer requires supporting material from the candidate.",
            f"Can the candidate provide the requested evidence? {text}",
        )
    if language_requirement(text):
        grade.ask_owner(
            "The posting requires evidence of language proficiency.",
            f"Can the candidate meet this language requirement? {text}",
        )
    if not AVAILABILITY.search(text):
        return
    past = re.search(
        r"\b(?:experience (?:with |in )?(?:participating in )?(?:an? )?on[- ]call|"
        r"(?:previous|prior) on[- ]call experience)\b",
        text,
        re.I,
    )
    if past and not re.search(r"\b(?:available|availability|willing|must join|weekends?)\b", text, re.I):
        if not any(entry.documents("on-call") or entry.documents("on call") for entry in history):
            grade.ask_owner(
                "The posting requires prior on-call experience.",
                f"Has the candidate participated in an on-call rotation? {text}",
            )
    else:
        grade.ask_owner(
            "The posting requires confirmation of availability.",
            f"Can the candidate meet this schedule? {text}",
        )


def _check_subjects(
    grade: Grade,
    clause: Clause,
    tools: tuple[str, ...],
    previous_tools: set[str],
    scoped: set[str],
    skills: set[str],
    history: list[Employment],
    required: list[tuple[str, ...]],
) -> None:
    for subject, role_phrase in evidence_subjects(clause.text):
        if role_phrase:
            if not any(
                entry.role == role_name(subject) or entry.documents(role_phrase) for entry in history
            ):
                grade.ask(
                    "clarify",
                    f"The profile does not establish prior service as {subject}.",
                    f"Has the candidate held this role? {clause.text}",
                )
            continue
        if AVAILABILITY.search(subject) or PEOPLE_MANAGEMENT.search(subject):
            continue
        if mentioned_tools(subject, set(tools)):
            continue
        name = tool_key(subject)
        if name in scoped or (name == "production" and scoped):
            continue
        if name in {"relational database", "relational databases", "rdbms"} and skills.intersection(
            {"postgresql", "mysql", "sqlite", "mariadb", "sql server"}
        ):
            continue
        if re.fullmatch(r"both (?:tools|platforms|technologies|languages|stacks|frameworks)", name):
            if len(previous_tools) == 2 and previous_tools <= skills:
                continue
        if not any(entry.documents(subject) for entry in history):
            required.append((name,))


def _check_scoped_tools(
    grade: Grade,
    text: str,
    skills: set[str],
    gaps: set[str],
    paid: dict[str, float | None],
    live: dict[str, float | None],
    history: list[Employment],
) -> set[str]:
    checked = set()
    for scope, group in scoped_tool_use(text, skills | gaps):
        checked.update(group)
        label = f"{scope} use of {' or '.join(group)}"
        years = live if scope == "production" else paid
        possible = [
            name for name in group if name not in gaps and years.get(name) != 0 and paid.get(name) != 0
        ]
        if not possible:
            grade.unsuitable.append(f"The profile rules out the required {label}.")
        elif any(
            years.get(name)
            or live.get(name)
            or any(entry.documents(name, production=scope == "production") for entry in history)
            for name in possible
        ):
            grade.supported.append(f"The profile confirms {label}.")
        else:
            grade.ask_owner(
                f"The profile does not establish {label}.",
                f"Can the candidate confirm {label}? {text}",
                fit=label,
            )
    return checked


def _skill_fit(
    grade: Grade,
    job: dict,
    posting: list[Clause],
    profile: dict,
    skills: set[str],
    history: list[Employment],
) -> None:
    required = [(tool_key(skill),) for skill in _strings(job, "required_skills")]
    named = {name for (name,) in required}
    preferred = {tool_key(skill) for skill in _strings(job, "preferred_skills")}
    mentioned = {tool_key(skill) for skill in _strings(job, "skills")}
    gaps = {tool_key(skill) for skill in _strings(profile, "missing_skills")}
    gaps.update(tool for tool, years in _tenure_map(profile, "tool_years").items() if years == 0)
    paid = _tenure_map(profile, "professional_tool_years")
    live = _tenure_map(profile, "production_tool_years")
    previous_tools = set()
    for clause in posting:
        prior = previous_tools
        tools = mentioned_tools(clause.text, skills | gaps)
        previous_tools = named if clause.priority != "preferred" and set(tools) == named else set()
        mentioned.update(tools)
        has_experience_minimum = bool(tenure_mentions(clause.text))
        if clause.priority == "required":
            if missing_qualification(clause):
                continue
            _personal_terms(grade, clause.text, history)
            scoped = set()
            if not has_experience_minimum:
                scoped = _check_scoped_tools(grade, clause.text, skills, gaps, paid, live, history)
            for standard in STANDARD.findall(clause.text):
                if any(entry.documents(standard) for entry in history):
                    skills.add(tool_key(standard))
            if PEOPLE_MANAGEMENT.search(clause.text) and not has_experience_minimum:
                required.append(("people management",))
            if UNSPECIFIED_TOOL.search(clause.text) and not tools:
                grade.ask(
                    "insufficient",
                    "The posting does not name the accepted technologies.",
                    "Which technologies meet the required qualification?",
                )
            elif re.search(
                r"\b(?:degree|licen[cs]e[ds]?|licensure|certified|certifications?|credentials?)\b",
                clause.text,
                re.I,
            ) and not (has_experience_minimum and CREDENTIAL_ALTERNATIVE.search(clause.text)):
                grade.ask_owner(
                    "A required credential needs verification.",
                    f"What evidence satisfies this requirement? {clause.text}",
                )
            else:
                tools = tuple(dict.fromkeys((*tools, *listed_skills(clause))))
                if not has_experience_minimum:
                    _check_subjects(grade, clause, tools, prior, scoped, skills, history, required)
                    tools = tuple(name for name in tools if name not in scoped)
        if not tools or has_experience_minimum:
            continue
        if clause.priority == "required":
            groups = tool_groups(clause.text, tools)
            if re.search(r"\bor(?: equivalent| similar)\b", clause.text, re.I):
                preferred.update(tools)
                if not all(skills.intersection(group) for group in groups):
                    grade.ask_owner(
                        f"The posting requires {', '.join(tools)} or equivalent experience.",
                        f"What evidence supports an equivalent skill? {clause.text}",
                        fit=f"{', '.join(tools)} or equivalent experience",
                    )
            else:
                required.extend(groups)
        elif clause.priority == "preferred":
            preferred.update(tools)
    for options in dict.fromkeys(required):
        skill = " or ".join(options)
        if skills.intersection(options):
            grade.supported.append(f"The saved skills include the required {skill}.")
        elif gaps.issuperset(options):
            grade.unsuitable.append(f"The profile explicitly lacks the required {skill}.")
        elif grade.guided:
            grade.ask_owner(
                f"The saved profile does not establish the required {skill}.",
                f"Does the candidate have experience with {skill}?",
                fit=skill,
            )
        else:
            grade.ask(
                "clarify",
                f"The saved profile does not establish the required {skill}.",
                f"Does the candidate have experience with {skill}?",
            )
    grade.score += min(12, len(skills & preferred) * 4) + min(9, len(skills & mentioned) * 3)


def grade(
    job: dict,
    profile: dict,
    preferences: dict,
    *,
    confirmed: frozenset[str] = frozenset(),
    guided: bool = False,
) -> dict:
    """Return a deterministic decision, fit score, reasons, and questions from the supplied facts."""
    if any(not isinstance(data, dict) for data in (job, profile, preferences)):
        raise ValueError("Job, profile, and preferences must be dictionaries")
    result = Grade(confirmed=confirmed, guided=guided)
    title = _text(job, "title")
    company = _text(job, "company")
    if _flag(job, "closed"):
        result.unsuitable.append("The posting is closed.")
    if company and _company(company) in {
        _company(item) for item in _strings(preferences, "excluded_companies")
    }:
        result.unsuitable.append("The employer is on the configured exclusion list.")
    if not title or not company:
        result.ask(
            "insufficient",
            "The posting does not establish a job title and employer.",
            "What title and employer appear on the original posting?",
        )
    posting = clauses(_text(job, "description"))
    material = any(
        clause.priority == "required"
        or _RESIDENCE.search(clause.text)
        or YEARS.search(clause.text)
        and mentioned_tools(clause.text, set())
        or re.search(
            r"\b(?:works?|write|own|support|integrate|implement|experienc\w+|build\w*|develop\w*|manag\w*|maintain\w*|base pay|"
            r"design\w*|operat\w*|creat\w*|extend\w*|ship\w*|qualif\w*|must|engineer\w*|required|remote|hybrid|onsite|salar(?:y|ies)|"
            r"clearance|sponsor\w*|authorization|citizens?(?:hip)?|pay range)\b",
            clause.text,
            re.I,
        )
        for clause in posting
    )
    structured = any(
        job.get(key) is not None and job.get(key) != []
        for key in (
            "required_years",
            "required_professional_years",
            "required_coding_years",
            "required_tool_years",
            "required_skills",
            "preferred_skills",
            "skills",
            "clearance",
            "clearance_required",
            "sponsorship",
        )
    )
    missing_terms = any(missing_qualification(clause) for clause in posting)
    if missing_terms or not (material or structured):
        result.ask(
            "insufficient",
            "The posting omits duties or requirements needed to assess eligibility.",
            "Can the employer’s full posting be retrieved?",
        )
    skills = {tool_key(skill) for skill in _strings(profile, "skills")}
    for key in ("tool_years", "professional_tool_years", "production_tool_years"):
        skills.update(tool for tool, years in _tenure_map(profile, key).items() if years)
    history = employment_history(profile)
    _role_fit(result, title, posting, preferences)
    _location_fit(result, job, posting, profile, preferences)
    _salary_fit(result, job, posting, preferences)
    _authorization_fit(result, job, posting, profile)
    _clearance_fit(result, job, posting, profile)
    _experience_fit(result, job, posting, profile, preferences, skills, history)
    _skill_fit(result, job, posting, profile, skills, history)
    if not (result.unsuitable or result.clarify or result.insufficient or result.supported):
        result.supported.append(
            "The supplied posting has no unresolved requirements under the configured search rules."
        )
    return result.result()
