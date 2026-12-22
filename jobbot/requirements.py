"""Read explicit conditions from employer-authored posting text."""

import html
import re
from dataclasses import dataclass


def normalized(text: str) -> str:
    return " ".join(text.casefold().split())


def contains(text: str, term: str) -> bool:
    return bool(re.search(rf"(?<![\w+#]){re.escape(term)}(?![\w+#])", text, re.I))


PREFERRED = re.compile(
    r"\b(?:preferred|a plus|nice[ -]to[ -]have|bonus(?: points)?|desirable|ideally|optional|"
    r"not (?:strictly )?(?:required|mandatory)|helpful)\b",
    re.I,
)
REQUIRED = re.compile(
    r"\b(?:must(?:[- ]have)?|(?:is |are )?required|minimum|mandatory|essential|need to|"
    r"(?:we|you|candidates?|applicants?) (?:need|require) (?:experience|knowledge|proficiency))\b",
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
            if part := part.strip():
                result.append(Clause(part, section))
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
    rf"(?:\+|(?:[-–—]|to)\s*{NUMBER}\+?|or more)?\s*[- ]?\s*(?P<unit>years?|yrs?|months?)\b",
    re.I,
)
EXPERIENCE = re.compile(
    r"\b(?:experience|background|professional|production|commercial|industry|enterprise|coding|"
    r"programming|engineer\w*|develop\w*|hands[ -]on|work(?:ing)?|using|used|building|projects?)\b",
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


def mentioned_tools(text: str, known_skills: set[str]) -> tuple[str, ...]:
    # Technology names outside the dictionary still require evidence in explicit skill slots.
    slots = re.findall(
        r"(?i:\b(?:experience (?:with|in|using)|knowledge of|proficiency (?:with|in)|"
        r"familiarity with|expertise in|either|or|and))\s+([A-Z][a-zA-Z0-9+#.-]{1,32})\b",
        text,
    )
    extra = (
        slots
        if re.search(r"\b(?:experience|familiarity|proficiency|knowledge|expertise)\b", text, re.I)
        else ()
    )
    return tuple(
        dict.fromkeys(
            tool_key(tool) for tool in (*TOOLS, *sorted(known_skills), *extra) if contains(text, tool)
        )
    )


def tool_alternatives(text: str, tools: tuple[str, ...]) -> bool:
    if len(tools) < 2:
        return False
    names = set(tools)
    names.update(label for label, canonical in TOOL_ALIASES.items() if canonical in tools)
    pattern = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
    mentions = list(re.finditer(rf"(?<![\w+#])(?:{pattern})(?![\w+#])", text, re.I))
    if len(mentions) < 2:
        return False
    span = text[mentions[0].start() : mentions[-1].end()]
    return bool(re.search(r"\bor\b|/|\b(?:either|one of)\b", span, re.I)) and not re.search(
        r"\band\b", span, re.I
    )


@dataclass(frozen=True)
class Experience:
    years: float
    scope: str
    tools: tuple[str, ...] = ()
    any_tool: bool = False
    alternative: bool = False
    preferred: bool = False


def experience_requirements(clause: Clause, known_skills: set[str]) -> list[Experience]:
    text = clause.text
    numbers = list(YEARS.finditer(text))
    if not numbers or (not EXPERIENCE.search(text) and not mentioned_tools(text, known_skills)):
        return []
    if re.search(
        r"\b(?:years? (?:of age|old)|company (?:history|operations)|years? since|"
        r"(?:company|team|organization|firm) with \d+\s*(?:plus|\+)?\s*years?)\b",
        text,
        re.I,
    ):
        return []
    alternative = bool(
        re.search(
            r"\bor equivalent|equivalent combination|\bor\s+[^.;]*\b(?:degree|bachelor|master|ph\.?d)\b",
            text,
            re.I,
        )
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
        if not tools:
            # Retain named tools absent from the profile and vocabulary when the wording gives a tool slot.
            unnamed = re.search(
                r"\b(?:experience (?:with|using|in)|using)\s+([A-Z][A-Za-z0-9+#.-]+)\b", tail
            )
            if unnamed:
                tools = (tool_key(unnamed[1]),)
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
        result.append(
            Experience(
                years,
                scope,
                tools,
                tool_alternatives(tail, tools),
                alternative,
                priority == "preferred",
            )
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
