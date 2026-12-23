"""Compare engineering specialties against titles, primary duties and documented jobs."""

import re
from dataclasses import dataclass

from .requirements import YEARS, Clause, contains, duration_years, normalized


def role_name(text: str) -> str:
    text = re.sub(r"[^\w+# ]", " ", normalized(text))
    for pattern, replacement in (
        (r"\b(?:back\s*end|server\s*side)\b", "backend"),
        (r"\bfront\s*end\b", "frontend"),
        (r"\bfull\s*stack\b", "fullstack"),
        (r"\bartificial intelligence\b", "ai"),
        (r"\b(?:developer|engineering)\b", "engineer"),
        (r"\bswe\b", "software engineer"),
    ):
        text = re.sub(pattern, replacement, text)
    return " ".join(text.split())


_MANAGEMENT = {"manager", "director", "head", "president", "vp"}
_SPECIALTY = re.compile(
    r"\b(?:customer success|sales|pre sales|support|quality assurance|qa|recruiting|"
    r"frontend|mobile|hardware|embedded|test automation)\b(?= (?:software )?engineer\b)"
)
_DUTIES = {
    "backend engineer": r"back[- ]?end|server[- ]side|(?:rest(?:ful)?|http) (?:apis?|endpoints?)|apis?|microservices?",
    "data engineer": r"etl|elt|(?:data|ingestion|batch|streaming|kafka) pipelines?|data (?:warehouse|infrastructure)",
    "platform engineer": r"(?:internal|developer|deployment) platform|ci/cd (?:workflows?|pipelines?)|deployment tooling",
}
_BUILD = re.compile(
    r"\b(?:(?:build|own|maintain|design|develop|implement|extend)(?:s|ing)?|"
    r"(?:creat|writ|operat)(?:es?|ing)|ship(?:s|ping)?)\b",
    re.I,
)


def title_matches(title: str, target: str) -> bool:
    words = set(title.split())
    if (_MANAGEMENT & words) - set(target.split()):
        return False
    if contains(target, "engineer") and any(
        not contains(target, term) for term in _SPECIALTY.findall(title)
    ):
        return False
    return bool(target and set(target.split()) <= words)


def duty_matches(title: str, target: str, posting: list[Clause]) -> bool:
    if (
        target not in _DUTIES
        or "engineer" not in title.split()
        or _MANAGEMENT.intersection(title.split())
        or _SPECIALTY.search(title)
    ):
        return False
    if target == "data engineer" and contains(title, "etl"):
        return True
    if target == "backend engineer" and contains(title, "api"):
        return True
    for clause in posting:
        if clause.priority == "preferred" or not (action := _BUILD.search(clause.text)):
            continue
        if re.search(
            r"\b(?:not|never|another team|partner with|collaborate with)\b",
            clause.text[: action.start()],
            re.I,
        ):
            continue
        objective = re.match(
            rf"((?:\s+[\w/-]+){{0,6}}?)\s+(?:{_DUTIES[target]})\b", clause.text[action.end() :], re.I
        )
        if objective and not re.search(
            r"\b(?:using|consume|consuming|integrate with|connect to|interfaces?|documentation|"
            r"front[- ]?end|clients?|dashboards?|tests?|against|for)\b",
            objective[1],
            re.I,
        ):
            return True
    return False


@dataclass(frozen=True)
class Employment:
    role: str
    years: float | None
    work: str

    def documents(self, subject: str, *, production: bool = False) -> bool:
        for sentence in re.split(r"[.;\n]+", self.work):
            if production and not re.search(
                rf"(?<![\w+#]){re.escape(subject)} (?:\w+ )?in production\b|"
                rf"(?<![\w-])production {re.escape(subject)}(?![\w+#])",
                sentence,
                re.I,
            ):
                continue
            if re.search(r"\b(?:no|not|never|without|planned|observed)\b", sentence, re.I):
                continue
            if contains(sentence, subject) and re.search(
                r"\b(?:used|developed|worked|implemented|operated|owned|built|maintained|"
                r"participated|joined|served|managed|supported|shipped|rotated|took)\b",
                sentence,
                re.I,
            ):
                return True
        return False

    def establishes(self, subject: str, years: float) -> bool:
        target = role_name(subject)
        return bool(
            self.years is not None
            and self.years >= years
            and contains(target, "engineer")
            and title_matches(self.role, target)
        )


def employment_history(profile: dict) -> list[Employment]:
    history = profile.get("employment", [])
    if not isinstance(history, list):
        raise ValueError("employment must be a list")
    result = []
    for entry in history:
        if not isinstance(entry, dict) or any(not isinstance(v, str) for v in entry.values()):
            raise ValueError("Employment entries must contain text fields")
        duration = YEARS.fullmatch(entry.get("duration", "").strip())
        result.append(
            Employment(
                role_name(entry.get("role") or entry.get("title", "")),
                duration_years(duration) if duration else None,
                entry.get("work", ""),
            )
        )
    return result
