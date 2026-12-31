"""Read explicit conditions from employer-authored posting text."""

import html
import re
from dataclasses import dataclass


def normalized(text: str) -> str:
    return " ".join(text.casefold().split())


def contains(text: str, term: str) -> bool:
    return bool(re.search(rf"(?<![\w+#]){re.escape(term)}(?![\w+#])", text, re.I))


PREFERRED = re.compile(
    r"\b(?:prefer(?:red|s)?|a plus|nice[ -]to[ -]have|bonus(?: points)?|desirable|ideally|optional|"
    r"ideal (?:applicant|candidate)|not (?:strictly )?(?:required|mandatory)|"
    r"no (?:business |overnight |international )?travel (?:is )?(?:required|necessary)|"
    r"no (?:prior )?(?:[\w+#.-]+ ){0,4}experience (?:is )?(?:required|necessary)|"
    r"helpful|would be (?:useful|welcome|beneficial))\b",
    re.I,
)
REQUIRED = re.compile(
    r"\b(?:must(?:[- ]have)?|(?:is |are )?required|minimum|mandatory|essential|need to|"
    r"(?:we|you|candidates?|applicants?) (?:need|require|expect)|requires|requirements include|"
    r"(?:is|are) (?:necessary|needed|a requirement)|firm requirement)\b",
    re.I,
)
_PREFERENCE_NOTE = re.compile(r"\(([^()]+? (?:preferred|optional|a plus))\)", re.I)
_DELIVERABLE = re.compile(
    r"\b(?:define|determine|specify|document) what (?:[\w-]+ ){1,5}(need to) (?:contain|include)\b",
    re.I,
)
HEADING = re.compile(
    r"^(?P<label>(?:preferred|desired|minimum|required|basic|essential) "
    r"(?:experience|qualifications|requirements|skills)|(?:nice[ -]to[ -]haves?|bonus(?: skills| points)?)|"
    r"(?:requirements|qualifications|what (?:you have|you(?:[’\']ll| will) (?:bring|need)|we(?:[’\']re| are) looking for)|"
    r"responsibilities|what you(?:[’\']ll| will) do|benefits|about (?:us|the role)|compensation|salary))"
    r"(?:\s*[:–—-]\s*(?P<body>.*))?$",
    re.I,
)


@dataclass(frozen=True)
class Clause:
    text: str
    section: str = ""

    @property
    def priority(self) -> str:
        preference = PREFERRED.search(self.text)
        required = REQUIRED.search(self.text)
        if required and required[0].casefold() == "need to":
            if (duty := _DELIVERABLE.search(self.text)) and duty.start(1) == required.start():
                required = REQUIRED.search(self.text, required.end())
        if required and (not preference or required.start() < preference.start()):
            return "required"
        if preference:
            return "preferred"
        return self.section


def _priority_groups(text: str) -> list[str]:
    if not REQUIRED.search(text) or not PREFERRED.search(text):
        return [text]
    groups = []
    start = 0
    priority = ""
    for item in re.finditer(r"(?:^|,\s+|\s+and\s+)(.+?)(?=,\s+|\s+and\s+|$)", text, re.I):
        marker = Clause(item[1]).priority
        if marker and priority and priority != marker:
            groups.append(text[start : item.start()])
            start = item.start(1)
        priority = marker or priority
    return [*groups, text[start:]]


def _conditions(part: str, section: str) -> list[Clause]:
    first = YEARS.search(part)
    if not first:
        return [Clause(part, section)]
    priority = Clause(part, section).priority
    prefix = re.search(r"\s+and\s+(?:have )?(?:at least )?$", part[: first.start()], re.I)
    conditions = []
    if prefix:
        conditions.append(Clause(part[: prefix.start()], priority))
        part = part[prefix.end() :]
    pieces = re.split(
        r"(?:\s+and\s+|,\s+(?:plus\s+)?)(?=(?:knowledge of|proficiency (?:in|with)|familiarity with|expertise in|"
        r"exposure to|fluency in|(?:be )?comfortable (?:in|with)|(?:have )?(?:a )?(?:strong |solid )?"
        r"(?:background|experience|expertise|proficiency|familiarity|knowledge|hands-on))\b)"
        rf"|(?<=experience)\s+and\s+(?!(?:at least )?{NUMBER}\b)",
        part,
        flags=re.I,
    )
    return conditions + [Clause(piece, priority) for piece in pieces]


def clauses(description: str) -> list[Clause]:
    text = html.unescape(description)
    text = re.sub(r"</(?:li|p|div|h[1-6]|tr|dt|dd)\s*>|<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("\u00a0", " ")
    text = re.sub(r"\b([A-Z])\.([A-Z])\.(?=\W|$)", r"\1\2", text)
    result = []
    section = ""
    for line in re.split(r"[\n•]+", text):
        line = line.strip(" \t\r-*")
        if heading := HEADING.fullmatch(line):
            label = heading["label"].casefold()
            if PREFERRED.search(label) or label.startswith("desired"):
                section = "preferred"
            elif label.startswith(
                (
                    "responsibilit",
                    "what you will do",
                    "what you’ll do",
                    "what you'll do",
                    "about",
                    "benefits",
                    "compensation",
                    "salary",
                )
            ):
                section = ""
            else:
                section = "required"
            line = heading["body"] or ""
        for part in re.split(
            r";|(?<=[!?])\s+|(?<=[^.\s]\.)\s+(?=[A-Z])|\s+\b(?:but|whereas)\b\s+", line
        ):
            if not (part := part.strip()):
                continue
            for note in _PREFERENCE_NOTE.findall(part):
                if not REQUIRED.search(note):
                    part = part.replace(f"({note})", "").strip()
                    result.append(Clause(note, "preferred"))
            for group in _priority_groups(part):
                result.extend(_conditions(group, section))
    return result


WORDS = {
    word: i
    for i, word in enumerate(
        ("zero one two three four five six seven eight nine ten eleven twelve").split()
    )
}
NUMBER = rf"(?:\d+(?:\.\d+)?|{'|'.join(WORDS)})"
YEARS = re.compile(
    rf"(?<![\w.,])(?P<number>{NUMBER}|a(?= (?:full )?(?:year|month)\b))(?:\s*\((?P<digits>\d+)\))?\s*"
    rf"(?:\+|(?:[-–—]|to)\s*{NUMBER}\+?|or more)?\s*[- ]?\s*(?:full\s+)?(?P<unit>years?|yrs?|months?)\b",
    re.I,
)
EMPLOYMENT_TERM = re.compile(
    r"\s+(?:(?:fixed[- ]term|renewable|employment|temporary) )?"
    r"(?:contract|assignment|term|commitment|degree|internship)\b",
    re.I,
)


def tenure_mentions(text: str) -> list[re.Match[str]]:
    return [
        match
        for match in YEARS.finditer(text)
        if not EMPLOYMENT_TERM.match(text, match.end())
        and not (
            match["number"].lower() == "a"
            and re.search(r"(?:\d[kK]?|once|twice|times?)\s+$", text[: match.start()])
        )
    ]


def duration_years(match: re.Match[str]) -> float:
    number = (match["digits"] or match["number"]).casefold()
    if number == "a":
        number = "one"
    years = float(WORDS[number] if number in WORDS else number)
    return years / 12 if match["unit"].casefold().startswith("month") else years


EXPERIENCE = re.compile(
    r"\b(?:experience|background|professional|production|commercial|industry|enterprise|coding|"
    r"programming|engineer\w*|develop\w*|hands[ -]on|work(?:ing)?|using|used|building|projects?)\b",
    re.I,
)
UNSPECIFIED_TOOL = re.compile(
    r"\b(?:approved|specified|designated|accepted) (?:\w+ ){0,3}"
    r"(?:tools?|platforms?|engines?|technologies|vendors?|systems?|languages?)\b",
    re.I,
)
UNDECIDED = re.compile(
    r"\b(?:TBD|to be (?:determined|announced|confirmed|assigned)|undecided|unspecified|"
    r"forthcoming|pending|not yet (?:known|confirmed|decided|assigned|available)|"
    r"yet to (?:decide|determine|finalize)|(?:still )?deciding (?:whether|where|which)|"
    r"will (?:follow|be (?:provided|included|determined|announced|assigned))|being updated)\b",
    re.I,
)
_EXTERNAL_TERMS = re.compile(
    r"\b(?:listed|provided|specified|described|defined|detailed) in (?:the |an? )?"
    r"(?:[\w-]+ ){0,3}(?:supplement|attachment|appendix)\b",
    re.I,
)


def missing_qualification(clause: Clause) -> bool:
    if clause.priority == "preferred":
        return False
    text = clause.text
    if not (UNDECIDED.search(text) or _EXTERNAL_TERMS.search(text)):
        return False
    return bool(
        re.search(
            r"\b(?:qualifications?|requirements?|responsibilities|duties|job description|assignments)\b",
            text,
            re.I,
        )
        or clause.priority == "required"
        and (
            clause.section == "required"
            or re.search(
                r"\b(?:skills?|tools?|technologies|languages?|platforms?|credentials?)\b", text, re.I
            )
        )
    )


CREDENTIAL_ALTERNATIVE = re.compile(
    r"\b(?:degree|bachelor['’]s|master['’]s|licen[cs]e|certification|credential)"
    rf"(?: in [^.;]{{1,100}}?)?,?\s+or\s+(?:(?:at least|a minimum of)\s+)?(?={NUMBER}\b)|"
    r"\bor\s+(?:an? )?(?:[\w'’.-]+ ){0,4}(?:degree|bachelor|master|ph\.?d|licen[cs]e|certification|credential)\b",
    re.I,
)
PEOPLE_MANAGEMENT = re.compile(
    r"\b(?:direct reports?|people management|(?:manag(?:e|ing|ed)|supervis(?:e|ing|ed)) "
    r"(?:(?:a|an|the|technical|engineering|software|development|\d+) )*"
    r"(?:teams?|engineers?|developers?|employees?|staff|people))\b",
    re.I,
)
LANGUAGE = re.compile(
    r"\b(?:fluen(?:t|cy)|bilingual|multilingual|native speaker|speak|spoken and written|written and spoken|"
    r"(?:calls?|meetings?|conversations?|interviews?) in (?:both )?(?-i:[A-Z])\w+ and (?-i:[A-Z])\w+)\b",
    re.I,
)
STANDARD = re.compile(r"\b(?:ISO[ -]?\d{4,5}|HIPAA|GDPR|PCI[- ]DSS|SOC 2)\b", re.I)
AVAILABILITY = re.compile(
    r"\b(?:on[- ]call|weekends?|(?:rotating|night|overnight|evening) shifts?|"
    r"(?:shift|pager|support) rotation|overnight|saturdays?|sundays?|"
    r"(?:must|to|will|can) (?:occasionally |regularly )?travel|"
    r"travel (?:to|up to|abroad|internationally|(?:is |will be )?(?:required|mandatory|necessary))|"
    r"(?:international|domestic|occasional|\d+%) travel|"
    r"(?:attend(?:ing)?|participat(?:e|ing) in|commit to) [^.;]{0,70}"
    r"(?:abroad|in person|on[- ]site|retreats?|off[- ]?sites?))\b",
    re.I,
)
TOOLS = (
    "Python",
    "SQL",
    "JavaScript",
    "TypeScript",
    "PostgreSQL",
    "Postgres",
    "MySQL",
    "Java",
    "C++",
    "C#",
    "Rust",
    "Go",
    "Golang",
    "Ruby",
    "Swift",
    "Kotlin",
    "PHP",
    "Terraform",
    "Kubernetes",
    "Docker",
    "AWS",
    "Azure",
    "GCP",
    "Google Cloud",
    "Snowflake",
    "BigQuery",
    "Databricks",
    "Spark",
    "PySpark",
    "dbt",
    "Airflow",
    "Kafka",
    "React",
    "Vue",
    "Next.js",
    "Node.js",
    "FastAPI",
    "Django",
    "Flask",
    "LangChain",
    "LangGraph",
    "Redis",
    "MongoDB",
    "Linux",
    "Git",
    ".NET",
    "Power BI",
    "Tableau",
    "Salesforce",
    "Fivetran",
    "Pandas",
    "NumPy",
    "PyTorch",
    "TensorFlow",
    "gRPC",
    "REST",
    "GraphQL",
)
TOOL_ALIASES = {
    "postgres": "postgresql",
    "golang": "go",
    "google cloud": "gcp",
    "nodejs": "node.js",
    "rest api": "rest",
    "rest apis": "rest",
    "restful": "rest",
    "amazon web services": "aws",
    "apache airflow": "airflow",
    "apache kafka": "kafka",
    "apache spark": "spark",
}


def tool_key(text: str) -> str:
    key = normalized(text)
    return TOOL_ALIASES.get(key, key)


def language_requirement(text: str) -> bool:
    def keep_spoken(match: re.Match[str]) -> str:
        if all(tool_key(word) in _TECHNOLOGIES for word in match.groups() if word):
            return ""
        return match[0]

    language = re.sub(r"(?i:\bfluen(?:t|cy) in )([\w+#]+)(?: and ([A-Z]\w+))?", keep_spoken, text)
    levels = re.findall(
        r"(?i:\b(?:business|native|conversational|professional|intermediate|advanced)[- ](?:level )?)"
        r"([A-Z][\w+#-]+)(?= (?:is|skills|proficiency|language)\b|[.]?$)",
        text,
    )
    return bool(LANGUAGE.search(language)) or any(tool_key(name) not in _TECHNOLOGIES for name in levels)


_TECHNOLOGIES = {tool_key(name) for name in TOOLS}


def evidence_subjects(text: str) -> list[tuple[str, str]]:
    """Preserve unrecognized domains alongside named tools in separate evidence requests."""
    markers = re.compile(
        r"\b(?:(?:experience|background|expertise|proficiency|familiarity|prior work) (?:in|with|using)|"
        r"knowledge of|must know|(?P<role>(?:experience|served|worked|acted) as))\s+(?:an? |the )?",
        re.I,
    )
    result = []
    for match in markers.finditer(text):
        subject = re.split(
            r",|\b(?:is|are|was|must|required|mandatory|essential|during|before|after|"
            r"and (?:a |an |have |experience |knowledge |expertise |proficiency |familiarity ))\b",
            text[match.end() :],
            maxsplit=1,
            flags=re.I,
        )[0].strip(" .")
        if subject:
            result.append((subject, match[0] + subject if match["role"] else ""))
    if not result and (
        prior := re.search(
            r"\b(?:prior|previous|demonstrated|proven)\s+([\w-]+(?:\s+[\w-]+){0,4}?)\s+experience\b",
            text,
            re.I,
        )
    ):
        result.append((prior[1], ""))
    return result


def listed_skills(clause: Clause) -> tuple[str, ...]:
    """Read simple lists in a requirements section or next to an explicit skill marker."""
    text = clause.text.rstrip(".")
    marker = re.match(
        r"^(?:required\s*:\s*|.*?\b(?:knowledge of|proficiency in|familiarity with|must know)\s+)",
        text,
        re.I,
    )
    if marker:
        text = text[marker.end() :]
    elif clause.section != "required" and not re.search(
        r"\s+(?:is )?(?:required|mandatory)$", text, re.I
    ):
        return ()
    text = re.sub(r"\s+(?:(?:is|are) )?(?:required|mandatory)$", "", text, flags=re.I)
    parts = re.split(r",\s*(?:and\s+|or\s+)?|\s+(?:and|or)\s+", text, flags=re.I)
    if all(re.fullmatch(r"[\w+.#-]+", part) for part in parts) and normalized(text) not in {
        "clearance",
        "authorization",
        "citizenship",
        "relocation",
        "travel",
        "onsite",
        "remote",
        "hybrid",
        "none",
    }:
        return tuple(tool_key(part) for part in parts)
    return ()


def mentioned_tools(text: str, known_skills: set[str]) -> tuple[str, ...]:
    slots = re.findall(
        r"(?i:\b(?:experience (?:with|in|using)|knowledge of|proficiency (?:with|in)|"
        r"familiarity with|expertise in|worked with|know|either|or|and))\s+([A-Z][a-zA-Z0-9+#.-]{1,32})\b",
        text,
    )
    extra = []
    if re.search(
        r"\b(?:experience|familiarity|proficiency|knowledge|expertise|know|worked with)\b", text, re.I
    ):
        extra = [slot for slot in slots if slot not in {"Apache", "Google", "Amazon", "Microsoft"}]
    standards = STANDARD.findall(text)
    return tuple(
        dict.fromkeys(
            tool_key(tool)
            for tool in (*TOOLS, *TOOL_ALIASES, *sorted(known_skills), *extra, *standards)
            if contains(text, tool)
        )
    )


def tool_groups(text: str, tools: tuple[str, ...]) -> list[tuple[str, ...]]:
    """Every group is required. Any one member satisfies a group."""
    if len(tools) < 2:
        return [tools] if tools else []
    names = set(tools)
    names.update(label for label, canonical in TOOL_ALIASES.items() if canonical in tools)
    pattern = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
    mentions = list(re.finditer(rf"(?<![\w+#])(?:{pattern})(?![\w+#])", text, re.I))
    if not mentions:
        return [(tool,) for tool in tools]
    groups = []
    start = 0
    for i, mention in enumerate(mentions):
        if i + 1 < len(mentions) and not re.search(
            r"\band\b", text[mention.end() : mentions[i + 1].start()], re.I
        ):
            continue
        group = tuple(dict.fromkeys(tool_key(m[0]) for m in mentions[start : i + 1]))
        span = text[mentions[start].start() : mention.end()]
        if re.search(r"\bor\b|/", span, re.I) or re.search(
            r"\bone of\s*$", text[: mentions[start].start()], re.I
        ):
            groups.append(group)
        else:
            groups.extend((tool,) for tool in group)
        start = i + 1
    return groups


def scoped_tool_use(text: str, known: set[str]) -> list[tuple[str, tuple[str, ...]]]:
    """Read explicit prior use separately from a description of the employer's stack."""
    result = []
    for match in re.finditer(
        r"\b(?:(?:production|professional) (?:experience|background) (?:with|in|using) "
        r"(?P<list>[^;]+?)(?=\s+(?:is|are|required|mandatory|and (?:have|must|be))\b|[.]?$)"
        r"|(?:production|professional) (?P<one>[\w+.#-]+) experience"
        r"|(?:worked with|used|deployed|operated|administered|experience (?:with|using)) "
        r"(?P<tool>[\w+.#-]+(?: [\w+.#-]+){0,2}?) (?:in production|professionally)"
        r"|(?P<prior>[\w+.#-]+) experience in production)(?=$|[\s.,;!?])",
        text,
        re.I,
    ):
        scope = "production" if contains(match[0], "production") else "professional"
        part = match["list"] or match["one"] or match["tool"] or match["prior"]
        tools = mentioned_tools(part, known) or (tool_key(part),)
        result.extend((scope, group) for group in tool_groups(part, tools))
    return result


@dataclass(frozen=True)
class Experience:
    years: float
    scope: str
    tools: tuple[str, ...] = ()
    any_tool: bool = False
    alternative: bool = False
    preferred: bool = False
    or_previous: bool = False


def _specialty(tail: str) -> str:
    subject = re.search(
        r"\b(?:building|developing|implementing|shipping|deploying|designing|operating|"
        r"maintaining|leading|managing|supporting|administering|testing|delivering) "
        r"((?:[\w+#.-]+ ){0,5}[\w+#.-]+)",
        tail,
        re.I,
    ) or re.search(
        r"\b(?:experience (?:with|in|using)|using|working with)\s+([\w+#.-]+(?:\s+[\w+#.-]+){0,3})"
        r"|^(?:of|in|with)\s+([\w+#.-]+(?:\s+[\w+#.-]+){0,3}?)\s+experience\b"
        r"|^(?:of|in|with)\s+([\w-]+ engineer(?:ing)?|[\w+#.-]+)(?=\s+(?:is )?required\b|[.]?$)"
        r"|\bas(?: an?)?\s+([\w+#-]+(?: [\w+#-]+){0,4}?)(?=\s+(?:(?:is|are) )?required\b|[.]?$)",
        tail,
        re.I,
    )
    if not subject:
        return ""
    name = next(part for part in subject.groups() if part).rstrip(".")
    name = re.split(r"\s+(?:is|are|required|and|or|professionally)\b", name, flags=re.I)[0]
    if re.fullmatch(
        r"(?:(?:professional|production|industry|commercial|paid|work|software|development|engineering|"
        r"programming|coding|experience|hands-on)\s*)+",
        name,
        re.I,
    ):
        return ""
    return tool_key(name)


def experience_requirements(clause: Clause, known_skills: set[str]) -> list[Experience]:
    text = clause.text
    numbers = tenure_mentions(text)
    if not numbers or (
        clause.priority != "required"
        and not EXPERIENCE.search(text)
        and not mentioned_tools(text, known_skills)
    ):
        return []
    if UNSPECIFIED_TOOL.search(text) and not mentioned_tools(text, known_skills):
        return []
    if re.search(
        r"\b(?:years? (?:of age|old)|company (?:history|operations)|years? since|"
        r"(?:we|our (?:company|team|firm)) (?:have|has|spent) (?:over |more than )?\d+\+? years?|"
        r"(?:company|team|organization|firm) with \d+\s*(?:plus|\+)?\s*years?)\b",
        text,
        re.I,
    ):
        return []
    alternative = bool(
        re.search(r"\bor equivalent|equivalent combination", text, re.I)
        or CREDENTIAL_ALTERNATIVE.search(text)
    )
    result = []
    for i, match in enumerate(numbers):
        years = duration_years(match)
        start = 0 if i == 0 else match.start()
        end = numbers[i + 1].start() if i + 1 < len(numbers) else len(text)
        phrase = text[start:end].strip(" ,")
        tail = text[match.end() : end].strip(" ,")
        tools = mentioned_tools(tail, known_skills) or mentioned_tools(phrase, known_skills)
        if PEOPLE_MANAGEMENT.search(phrase):
            tools = tuple(dict.fromkeys((*tools, "people management")))
        if not tools and (specialty := _specialty(tail)):
            tools = (specialty,)
        priority = Clause(phrase, clause.priority).priority
        personal = (
            r"\b(?:personal|side|academic|hobby|school|portfolio|coursework|projects? (?:count|accepted)|"
            r"open[- ]source|outside (?:paid )?employment)\b"
        )
        professional = r"\b(?:professional(?:ly)?|industry|enterprise|commercial|employment|paid)\b"
        if re.search(personal, phrase, re.I) and not re.search(
            r"\b(?:excluding|does not include|does not count|only)\b", phrase, re.I
        ):
            scope = "coding"
        elif contains(phrase, "production"):
            scope = "production"
        elif re.search(professional, phrase, re.I):
            scope = "professional"
        elif re.search(r"\b(?:coding|programming|writing code)\b", phrase, re.I):
            scope = "coding"
        else:
            scope = "general"
        groups = tool_groups(phrase, tools)
        has_choice = any(len(group) > 1 for group in groups)
        if not has_choice:
            groups = [tools]
        or_previous = i > 0 and bool(re.search(r"\bor\s+(?:at least\s+)?$", text[: match.start()], re.I))
        result.extend(
            Experience(
                years,
                scope,
                group,
                has_choice and len(group) > 1,
                alternative,
                priority == "preferred",
                or_previous and index == 0,
            )
            for index, group in enumerate(groups)
        )
    return result


_AMOUNT = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*([kK])?"
_SALARY = re.compile(
    rf"(?:\bUSD\s*\$?\s*|\$\s*){_AMOUNT}(?:\s*(?:[–—-]|to)\s*(?:USD\s*)?\$?\s*{_AMOUNT})?", re.I
)


def base_salaries(posting: list[Clause]) -> list[tuple[int | None, int | None]]:
    result = []
    for clause in posting:
        text = clause.text
        if not re.search(
            r"\b(?:salar(?:y|ies)|base (?:pay|compensation)|annual pay|pay range)\b", text, re.I
        ):
            continue
        if re.search(
            r"\b(?:CAD|AUD|NZD|SGD|HKD|EUR|GBP|hourly|daily|per (?:hour|day|week|month)|total compensation|OTE)\b|(?:CA|AU|C|A)\$|/\s*(?:hr|h|mo|wk)\b",
            text,
            re.I,
        ):
            continue
        match = _SALARY.search(text)
        if not match:
            continue
        first = float(match[1].replace(",", ""))
        low = int(first * (1000 if match[2] or (match[4] and first < 1000) else 1))
        high = int(float(match[3].replace(",", "")) * (1000 if match[4] else 1)) if match[3] else None
        if not high:
            if re.search(r"\b(?:up to|maximum|ceiling)\b", text[: match.start()], re.I):
                low, high = None, low
            elif not re.search(r"\b(?:from|start(?:s|ing)? at|min(?:imum)?|at least)\b|\+", text, re.I):
                high = low
        if (high or low or 0) >= 1_000 and (low is None or high is None or low <= high):
            result.append((low, high))
    return result
