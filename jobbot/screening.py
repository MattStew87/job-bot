import math
import re
from collections import defaultdict
from itertools import islice, zip_longest

from .jobs import employer_id
from .requirements import clauses
from .role_context import duty_matches, role_name

_WORD = re.compile(r"[\w+#]+")
_GENERIC = {
    "engineer",
    "engineering",
    "software",
    "developer",
    "specialist",
    "consultant",
    "of",
    "and",
    "the",
}
_TECHNICAL = {"engineer", "engineering", "developer", "programmer", "analyst", "architect", "scientist"}
_EARLY = re.compile(r"\b(?:junior|associate|entry[ -]level|early career|new grad|engineer i)\b", re.I)


def words(text):
    return set(_WORD.findall(text.casefold()))


def balanced(items):
    groups = defaultdict(list)
    for item in items:
        groups[employer_id(item.job["company"])].append(item)
    for group in groups.values():
        group.sort(key=lambda x: (x.priority, x.job.get("posted_at", "")), reverse=True)
    for wave in zip_longest(*groups.values()):
        yield from sorted((x for x in wave if x), key=lambda x: -x.priority)


def screen(pool, prefs, stats):
    targets = [role_name(role) for role in prefs["roles"]]
    roles = [words(role) for role in targets]
    specialties = set().union(*roles) - _GENERIC
    excluded = [tuple(_WORD.findall(term.casefold())) for term in prefs["excluded_title_terms"]]
    excluded_companies = {employer_id(c) for c in prefs["excluded_companies"]}
    priority_companies = {employer_id(c) for c in prefs["priority_companies"]}
    strong, related = [], []
    stats["screened"] = len(pool)
    for listing in pool:
        job = listing.job
        company = employer_id(job["company"])
        title = _WORD.findall(job["title"].casefold())
        heading = " " + " ".join(title) + " "
        if (
            job.get("closed")
            or company in excluded_companies
            or any(term and " " + " ".join(term) + " " in heading for term in excluded)
        ):
            stats["explicit_exclusions"] += 1
            continue
        normalized = role_name(job["title"])
        tokens = set(normalized.split())
        direct = any(role and role <= tokens for role in roles)
        domain = tokens & specialties
        duties = words(job.get("description", "")[:4000]) & specialties
        technical = bool(tokens & _TECHNICAL)
        if not direct and not domain and not (technical and duties) and len(duties) < 2:
            if technical:
                posting = clauses(job.get("description", "")[:4000])
                direct = any(duty_matches(normalized, role, posting) for role in targets)
            if not direct:
                stats["unrelated"] += 1
                continue
        location = job.get("location", "").casefold()
        local = any(city.split(",")[0].casefold() in location for city in prefs["locations"])
        remote = "remote" in location or job.get("arrangement") == "remote"
        listing.priority = (
            8 * direct
            + 3 * min(2, len(domain))
            + min(3, len(duties))
            + 3 * (local or (remote and "remote" in prefs["arrangements"]))
            + 2 * bool(_EARLY.search(heading))
            + (company in priority_companies)
        )
        if direct or (technical and domain and duties):
            strong.append(listing)
        else:
            related.append(listing)
    return strong, related


def mix(strong, related, stats):
    exploration = max(4, math.ceil(math.sqrt(len(related))))
    stats["sampled"] = min(len(related), exploration)
    stats["outside_sample"] = len(related) - stats["sampled"]
    adjacent = islice(balanced(related), exploration)
    selected = []
    for i, item in enumerate(balanced(strong), 1):
        selected.append(item)
        if i % 3 == 0 and (candidate := next(adjacent, None)):
            selected.append(candidate)
    selected.extend(adjacent)
    return selected
