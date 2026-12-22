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
    r"not (?:strictly )?(?:required|mandatory)|helpful|would be (?:useful|welcome|beneficial))\b",
    re.I,
)
REQUIRED = re.compile(
    r"\b(?:must(?:[- ]have)?|(?:is |are )?required|minimum|mandatory|essential|need to|"
    r"(?:we|you|candidates?|applicants?) (?:need|require)|requires)\b",
    re.I,
)
HEADING = re.compile(
    r"^(?P<label>(?:preferred|desired|minimum|required|basic|essential) "
    r"(?:experience|qualifications|requirements|skills)|(?:nice[ -]to[ -]haves?|bonus(?: skills| points)?)|"
    r"(?:requirements|qualifications|what (?:you(?:[’\']ll| will) (?:bring|need)|we(?:[’\']re| are) looking for)|"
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
        if required and (not preference or required.start() < preference.start()):
            return "required"
        if preference:
            return "preferred"
        return self.section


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
            if REQUIRED.search(part) and PREFERRED.search(part):
                parts = re.split(r",\s+|\s+and\s+", part, flags=re.I)
                if all(REQUIRED.search(p) or PREFERRED.search(p) for p in parts):
                    result.extend(Clause(p, section) for p in parts)
                    continue
            pieces = [part]
            if YEARS.search(part):
                pieces = re.split(
                    r"\s+and\s+(?=(?:knowledge of|proficiency in|familiarity with|expertise in)\b)"
                    rf"|(?<=experience)\s+and\s+(?!{NUMBER}\b)",
                    part,
                    flags=re.I,
                )
            result.extend(Clause(piece, Clause(part, section).priority) for piece in pieces)
    return result


WORDS = {
    word: i
    for i, word in enumerate(
        ("zero one two three four five six seven eight nine ten eleven twelve").split()
    )
}
NUMBER = rf"(?:\d+(?:\.\d+)?|{'|'.join(WORDS)})"
YEARS = re.compile(
    rf"(?<![\w.,])(?P<number>{NUMBER})(?:\s*\((?P<digits>\d+)\))?\s*"
    rf"(?:\+|(?:[-–—]|to)\s*{NUMBER}\+?|or more)?\s*[- ]?\s*(?:full\s+)?(?P<unit>years?|yrs?|months?)\b",
    re.I,
)
EMPLOYMENT_TERM = re.compile(
    r"\s+(?:(?:fixed[- ]term|renewable|employment|temporary) )?"
    r"(?:contract|assignment|term|commitment|degree|internship)\b",
    re.I,
)


def tenure_mentions(text: str) -> list[re.Match[str]]:
    return [match for match in YEARS.finditer(text) if not EMPLOYMENT_TERM.match(text, match.end())]


EXPERIENCE = re.compile(
    r"\b(?:experience|background|professional|production|commercial|industry|enterprise|coding|"
    r"programming|engineer\w*|develop\w*|hands[ -]on|work(?:ing)?|using|used|building|projects?)\b",
    re.I,
)
UNSPECIFIED_TOOL = re.compile(
    r"\b(?:to be determined|TBD|unspecified)\b|"
    r"\b(?:approved|specified|designated|accepted) (?:\w+ ){0,3}"
    r"(?:tools?|platforms?|engines?|technologies|vendors?|systems?|languages?)\b",
    re.I,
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
    r"\b(?:fluen(?:t|cy)|bilingual|multilingual|native speaker|speak|spoken and written|written and spoken)\b",
    re.I,
)
AVAILABILITY = re.compile(
    r"\b(?:on[- ]call|weekends?|(?:rotating|night|overnight|evening) shifts?|"
    r"(?:shift|pager|support) rotation|willing(?:ness)? to travel)\b",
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
)
TOOL_ALIASES = {"postgres": "postgresql", "golang": "go", "google cloud": "gcp", "nodejs": "node.js"}


def tool_key(text: str) -> str:
    key = normalized(text)
    return TOOL_ALIASES.get(key, key)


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
    # Technology names outside the dictionary still require evidence in explicit skill slots.
    slots = re.findall(
        r"(?i:\b(?:experience (?:with|in|using)|knowledge of|proficiency (?:with|in)|"
        r"familiarity with|expertise in|know|either|or|and))\s+([A-Z][a-zA-Z0-9+#.-]{1,32})\b",
        text,
    )
    extra = (
        slots
        if re.search(r"\b(?:experience|familiarity|proficiency|knowledge|expertise|know)\b", text, re.I)
        else ()
    )
    return tuple(
        dict.fromkeys(
            tool_key(tool) for tool in (*TOOLS, *sorted(known_skills), *extra) if contains(text, tool)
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


@dataclass(frozen=True)
class Experience:
    years: float
    scope: str
    tools: tuple[str, ...] = ()
    any_tool: bool = False
    alternative: bool = False
    preferred: bool = False
    or_previous: bool = False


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
        number = (match["digits"] or match["number"]).casefold()
        years = float(WORDS[number] if number in WORDS else number)
        if match["unit"].casefold().startswith("month"):
            years /= 12
        start = 0 if i == 0 else match.start()
        end = numbers[i + 1].start() if i + 1 < len(numbers) else len(text)
        phrase = text[start:end].strip(" ,")
        tail = text[match.end() : end].strip(" ,")
        tools = mentioned_tools(tail, known_skills) or mentioned_tools(phrase, known_skills)
        if PEOPLE_MANAGEMENT.search(phrase):
            tools = tuple(dict.fromkeys((*tools, "people management")))
        if not tools:
            unnamed = re.search(
                r"\b(?:experience (?:with|in|using)|using|working with)\s+([\w+#.-]+(?:\s+[\w+#.-]+){0,2})"
                r"|^(?:of|in|with)\s+([\w+#.-]+(?:\s+[\w+#.-]+){0,3}?)\s+experience\b"
                r"|^(?:of|in|with)\s+([\w+#.-]+)(?=\s+(?:is )?required\b|$)",
                tail,
                re.I,
            )
            if unnamed:
                subject = next(part for part in unnamed.groups() if part).rstrip(".")
                subject = re.split(r"\s+(?:is|are|required|and|or)\b", subject, flags=re.I)[0]
                if not re.fullmatch(
                    r"(?:(?:professional|production|industry|commercial|paid|work|software|development|engineering|programming|coding|experience|hands-on)\s*)+",
                    subject,
                    re.I,
                ):
                    tools = (tool_key(subject),)
        priority = Clause(phrase, clause.section).priority
        personal = r"\b(?:personal|side|academic|hobby|school|portfolio|coursework|projects? (?:count|accepted))\b"
        professional = r"\b(?:professional|production|industry|enterprise|commercial|employment|paid)\b"
        if re.search(personal, phrase, re.I) and not re.search(
            r"\b(?:excluding|does not include|does not count|only)\b", phrase, re.I
        ):
            scope = "coding"
        elif re.search(professional, phrase, re.I):
            scope = "professional"
        elif re.search(r"\b(?:coding|programming)\b", phrase, re.I):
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
        if not re.search(r"\b(?:salary|base (?:pay|compensation)|annual pay|pay range)\b", text, re.I):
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
            elif not re.search(r"\b(?:from|starting at|min(?:imum)?|at least)\b|\+", text, re.I):
                high = low
        if (high or low or 0) >= 1_000 and (low is None or high is None or low <= high):
            result.append((low, high))
    return result
