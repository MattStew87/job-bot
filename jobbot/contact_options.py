"""Turn scoped browser observations into evidence-backed contact routes."""

import re
import unicodedata
from email.errors import HeaderParseError
from email.headerregistry import Address
from typing import Literal, NotRequired
from urllib.parse import parse_qs, unquote, urljoin, urlsplit, urlunsplit

from playwright.sync_api import Locator
from typing_extensions import TypedDict

from .commands import tool
from .db import Problem


class ContactObservation(TypedDict):
    role: Literal["button", "link", "menuitem", "text"]
    label: str
    enabled: bool
    href: NotRequired[str]
    description: NotRequired[str]
    visible_text: NotRequired[str]


class ContactRoute(TypedDict):
    channel: Literal["email", "linkedin_message", "linkedin_connection"]
    recipient: str
    evidence_url: str
    observation: str
    verified: bool
    free: bool


class LinkedInCheck(TypedDict):
    status: Literal["inspected", "profile_not_found", "unable_to_check"]
    source_url: NotRequired[str]
    observed_name: NotRequired[str]
    observations: NotRequired[list[ContactObservation]]
    more_menu: NotRequired[Literal["opened", "absent"]]
    public: NotRequired[bool]
    reason: NotRequired[str]


_ACTION_ROLES = {"button", "link", "menuitem"}
_PROFILE_PATH = re.compile(r"/in/([\w-]+)(?:/overlay/contact-info)?/?", re.I)
_PAID = re.compile(r"\b(?:in[ -]?mail|premium|(?:message|inmail) credits?|upgrade)\b", re.I)
_UNAVAILABLE = re.compile(
    r"\b(?:unavailable|disabled|pending|withdraw|cancel|already connected|sign in|log in|"
    r"cannot|can't|not free|not available|restricted)\b",
    re.I,
)
_FIRST_DEGREE = re.compile(r"(?:1st|first)(?:[ -]degree)?(?: connection)?", re.I)
_FREE_CONTEXT = (
    r"(?:you can (?:send (?:a )?message to|message) (?:this (?:member|person)|{name}) for free"
    r"|(?:this (?:member|person)|{name}) (?:accepts|allows) free messages"
    r"|(?:direct )?messaging is free|free messaging)"
)
_MESSAGE = re.compile(r"(?:(?:send (?:a )?)?(?:free |direct )?message)(?: (?:to )?(.+))?", re.I)
_MESSAGE_WORD = re.compile(r"\b(?:in[ -]?mail|messag)", re.I)
_CONNECT = re.compile(
    r"(?:connect|request to connect|(?:send (?:a )?)?connection (?:request|invite|invitation))"
    r"(?: (?:with |to )?(.+))?|invite(?: (.+?))? to connect",
    re.I,
)
_DISCLOSURES = re.compile(
    r"(?:more(?: actions| options)?|contact (?:info(?:rmation)?|details))(?: for (.+))?", re.I
)
_EMAIL_LABEL = re.compile(
    r"(?:(?:work|professional|business|public) )?e-?mail(?: address)?"
    r"|(?:contact by|send an?) e-?mail|contact|get in touch",
    re.I,
)
_NAMED_EMAIL = re.compile(r"(?:(?:work|professional|business) )?e-?mail (.+)", re.I)
_TEXT_ADDRESS = re.compile(
    r"(?:(?:(?:work|professional|business|public) )?e-?mail(?: address)?\s*[:·]\s*)?"
    r"([^\s<>]+@[^\s<>]+)",
    re.I,
)
_RETIRED_ADDRESS = re.compile(
    r"(?<![\w@.+-])(?:retired|obsolete|invalid|inactive|outdated|deactivated|disabled|"
    r"no longer (?:active|valid|monitored|in use|works?)|(?:do not|don['’]t) (?:use|email|contact))"
    r"(?![\w@+-]|\.\w)",
    re.I,
)
_SHARED = {
    "admin",
    "careers",
    "contact",
    "hello",
    "help",
    "hiring",
    "hr",
    "info",
    "jobs",
    "office",
    "press",
    "recruiting",
    "recruitment",
    "sales",
    "support",
    "team",
}


def _clean(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split())


def _web_url(value: str) -> str:
    if not value or len(value) > 2000 or any(c.isspace() or c == "\\" or ord(c) < 32 for c in value):
        return ""
    try:
        parts = urlsplit(value)
        host = parts.hostname or ""
        if (
            parts.scheme in {"http", "https"}
            and "." in host
            and not (parts.username is not None or parts.password is not None or parts.port is not None)
        ):
            return urlunsplit((parts.scheme, host, parts.path or "/", parts.query, ""))
    except ValueError:
        pass
    return ""


def linkedin_profile(value: str) -> str:
    parts = urlsplit(_web_url(value))
    host = parts.hostname or ""
    if host == "linkedin.com" or host.endswith(".linkedin.com"):
        if match := _PROFILE_PATH.fullmatch(unquote(parts.path)):
            return "https://www.linkedin.com/in/" + match[1].casefold()
    return ""


def _address(value: str) -> str:
    if not isinstance(value, str):
        return ""
    if len(value) > 254 or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+", value):
        return ""
    try:
        address = Address(addr_spec=value)
    except (ValueError, HeaderParseError):
        return ""
    domain = address.domain.split(".")
    local = address.username.casefold()
    if (
        len(domain) < 2
        or len(local) > 64
        or re.split(r"[+._-]", local)[0] in _SHARED
        or local.partition("+")[0] in {"no-reply", "noreply", "do-not-reply"}
        or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", x, re.I) for x in domain)
    ):
        return ""
    return value.casefold()


def published_email(recipient: str, observation: str) -> str:
    address = _address(recipient)
    if not address or _RETIRED_ADDRESS.search(observation):
        return ""
    rest, matches = re.subn(
        rf"(?<![\w.!#$%&'*+/=?^_\x60{{|}}~@-]){re.escape(address)}(?![\w@-]|\.\w)",
        "",
        observation,
        flags=re.I,
    )
    return address if matches and "@" not in rest else ""


def verified_email(item: ContactObservation, *, name: str, public: bool) -> str:
    """Return an individual's address from an enabled item in their public professional scope."""
    if not public or not item["enabled"]:
        return ""
    label = _clean(item["label"])
    href = item.get("href", "")
    text = _clean(item.get("visible_text", ""))
    description = _clean(item.get("description", ""))
    if any(_RETIRED_ADDRESS.search(value) for value in (label, text, description)):
        return ""
    if href.casefold().startswith("mailto:") and item["role"] in _ACTION_ROLES:
        raw_address, _, query = href[7:].partition("?")
        if re.search(r"%0[ad]", href, re.I) or {"to", "cc", "bcc"} & {
            key.casefold() for key in parse_qs(query, keep_blank_values=True)
        }:
            return ""
        address = _address(unquote(raw_address))
        shown = _TEXT_ADDRESS.fullmatch(label)
        named = _NAMED_EMAIL.fullmatch(label)
        if address and (
            (shown and _address(shown[1]) == address)
            or _EMAIL_LABEL.fullmatch(label)
            or (named and named[1].casefold() == name.casefold())
        ):
            if any(
                "@" in value and not published_email(address, value) for value in (text, description)
            ):
                return ""
            visible = _TEXT_ADDRESS.fullmatch(text)
            other = _NAMED_EMAIL.fullmatch(text) if not _EMAIL_LABEL.fullmatch(text) else None
            if visible:
                return address if _address(visible[1]) == address else ""
            if not other or other[1].casefold() == name.casefold():
                return address
    elif not href and item["role"] == "text" and (matched := _TEXT_ADDRESS.fullmatch(label)):
        return _address(matched[1])
    return ""


def _linkedin_destination(href: str, profile_url: str, channel: str) -> bool:
    if not href or href == "#":
        return True
    link = _web_url(urljoin(profile_url + "/", href))
    if not link:
        return False
    parts = urlsplit(link)
    if parts.hostname not in {"linkedin.com", "www.linkedin.com"}:
        return False
    path = unquote(parts.path).rstrip("/").casefold()
    profile_path = urlsplit(profile_url).path
    if channel == "linkedin_connection":
        return path == f"{profile_path}/overlay/connect" and not parts.query
    return (
        path in {f"{profile_path}/overlay/message", "/messaging/compose", "/messaging/thread/new"}
        and not parts.query
    )


def _message_action(label: str) -> tuple[re.Match | None, bool]:
    plain = re.sub(r" for free$", "", label, flags=re.I)
    free = plain != label or bool(re.match(r"^(?:send (?:a )?)?free message\b", label, re.I))
    return _MESSAGE.fullmatch(plain), free


def _linkedin_option(
    item: ContactObservation, *, channel: str, name: str, profile_url: str, first_degree: str = ""
) -> tuple[str, str]:
    if item["role"] not in _ACTION_ROLES:
        return "", ""
    label = _clean(item["label"])
    description = _clean(item.get("description", ""))
    text = _clean(item.get("visible_text", ""))
    href = item.get("href", "")
    if channel == "linkedin_message":
        matched, free = _message_action(label)
        if not matched:
            return "", "paid_route" if _PAID.search(label) and _MESSAGE_WORD.search(label) else ""
    else:
        matched = _CONNECT.fullmatch(label)
        free = True
        if not matched:
            return "", ""
    for source in (label, description, text, unquote(href)):
        if _PAID.search(source):
            return "", "paid_route"
        if _UNAVAILABLE.search(source):
            return "", "unverified_route"
    alternates = (
        [(text, *_message_action(text)), (description, *_message_action(description))]
        if channel == "linkedin_message"
        else [(text, _CONNECT.fullmatch(text), False)]
    )
    if any(
        target.casefold() != name.casefold()
        for action in (matched, *(alternate for _, alternate, _ in alternates))
        if action
        for target in action.groups()
        if target
    ):
        return "", "different_contact"
    if not profile_url or not item["enabled"] or not _linkedin_destination(href, profile_url, channel):
        return "", "unverified_route"
    if channel == "linkedin_message" and not free:
        for wording, action, advertised_free in alternates:
            if action and advertised_free:
                return wording, ""
        known_free = re.fullmatch(_FREE_CONTEXT.format(name=re.escape(name)), description, re.I)
        if not (first_degree or known_free):
            return "", "unverified_route"
        return description if known_free else first_degree, ""
    return label, ""


def verified_linkedin_message(
    item: ContactObservation, *, name: str, profile_url: str, first_degree: str = ""
) -> str:
    """Return the specific free-message evidence, using an observed profile badge when present."""
    marker = _clean(first_degree).strip(".")
    evidence, _ = _linkedin_option(
        item,
        channel="linkedin_message",
        name=_clean(name),
        profile_url=linkedin_profile(profile_url),
        first_degree=marker if _FIRST_DEGREE.fullmatch(marker) else "",
    )
    return evidence


def verified_linkedin_connection(item: ContactObservation, *, name: str, profile_url: str) -> str:
    """Return the label of an available profile invitation."""
    evidence, _ = _linkedin_option(
        item, channel="linkedin_connection", name=_clean(name), profile_url=linkedin_profile(profile_url)
    )
    return evidence


def more_menu_available(observations: list[ContactObservation]) -> bool:
    return any(
        item["enabled"]
        and item["role"] in _ACTION_ROLES
        and re.fullmatch(r"more(?: actions| options)?(?: for .+)?", _clean(item["label"]), re.I)
        for item in observations
    )


@tool()
def inspect_contact_options(
    store,
    name: str,
    observed_name: str,
    source_url: str,
    observations: list[ContactObservation],
    profile_url: str = "",
    public: bool = False,
) -> dict:
    """Interpret visible items from the named person's profile, open menu, or professional bio."""
    name, observed_name = _clean(name), _clean(observed_name)
    source_url = _web_url(source_url)
    if not source_url or not name or not observed_name or max(len(name), len(observed_name)) > 150:
        raise ValueError("Provide a web source and the candidate name observed in that scope.")
    if len(observations) > 100 or any(
        len(item.get(field, "")) > limit
        for item in observations
        for field, limit in (("label", 300), ("description", 300), ("visible_text", 300), ("href", 2000))
    ):
        raise ValueError("Provide at most 100 short contact observations.")
    profile = linkedin_profile(source_url)
    expected_profile = linkedin_profile(profile_url)
    if profile_url and not expected_profile:
        raise Problem(
            "For a public bio use source_url and omit profile_url. Only LinkedIn profiles belong in profile_url."
        )
    if name.casefold() != observed_name.casefold() or (
        profile and expected_profile and profile != expected_profile
    ):
        return {"routes": [], "diagnostics": [{"reason": "different_contact"}]}

    first_degree = next(
        (
            marker
            for item in observations
            if item["role"] == "text" and item["enabled"]
            if _FIRST_DEGREE.fullmatch(marker := _clean(item["label"]).strip("."))
        ),
        "",
    )
    routes = {}
    diagnostics = []
    for index, item in enumerate(observations):
        label = _clean(item["label"])
        if address := verified_email(item, name=name, public=public):
            method = "visible mailto link" if item.get("href") else "published text"
            routes.setdefault(("email", address), f'{address} published as {method} "{label[:180]}".')
            continue
        if item.get("href", "").casefold().startswith("mailto:") or _TEXT_ADDRESS.fullmatch(label):
            diagnostics.append({"index": index, "reason": "unverified_route"})
            continue
        if item["role"] in _ACTION_ROLES and item["enabled"]:
            menu = _DISCLOSURES.fullmatch(label)
            if menu and (not menu[1] or menu[1].casefold() == name.casefold()):
                diagnostics.append({"index": index, "reason": "additional_contact_options"})
                continue
        for channel in ("linkedin_message", "linkedin_connection"):
            evidence, reason = _linkedin_option(
                item, channel=channel, name=name, profile_url=profile, first_degree=first_degree
            )
            if evidence:
                quote = f'{item["role"]} "{label[:220]}"'
                if evidence != label:
                    quote += f' with "{evidence[:220]}"'
                routes.setdefault((channel, profile), f"Profile offered {quote}.")
            elif reason:
                diagnostics.append({"index": index, "reason": reason})
    order = {"email": 0, "linkedin_message": 1, "linkedin_connection": 2}
    return {
        "routes": [
            ContactRoute(
                channel=channel,
                recipient=recipient,
                evidence_url=profile if channel != "email" else source_url,
                observation=evidence,
                verified=True,
                free=True,
            )
            for (channel, recipient), evidence in sorted(
                routes.items(), key=lambda entry: order[entry[0][0]]
            )
        ],
        "diagnostics": diagnostics,
    }


_OBSERVE_SCOPE = r"""root => {
    const clean = text => (text || '').replace(/\s+/g, ' ').trim();
    const references = (el, key) => clean(el.getAttribute(key)).split(' ')
        .map(id => document.getElementById(id)?.textContent).filter(Boolean).join(' ');
    const actions = 'button, input[type=button], a[href], [role=menuitem], [role=button], [role=link]';
    const text = 'p, span, small, dd, li, div, [role=status]';
    const ancillary = 'aside, nav, footer, [role=complementary], [role=navigation]';
    if (root.matches('body, html, main, [role=main]'))
        throw new Error('Select the candidate profile card, menu, or contact details section.');
    const result = [];
    for (const el of [root, ...root.querySelectorAll(actions + ', ' + text)]) {
        if (!el.matches(actions + ', ' + text) || el.closest('[inert], [aria-hidden=true]') ||
                !el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) continue;
        const section = el.closest(ancillary);
        if (section && section !== root && root.contains(section)) continue;
        const explicit = el.getAttribute('role');
        const role = ['menuitem', 'button', 'link'].includes(explicit) ? explicit :
            el.matches('button, input[type=button]') ? 'button' :
            el.matches('a[href]') ? 'link' : 'text';
        if (role === 'text' && (el.closest(actions) || el.querySelector(actions + ', ' + text))) continue;
        const shown = clean(el.innerText || el.value);
        const label = clean(references(el, 'aria-labelledby') || el.getAttribute('aria-label') ||
            shown || el.getAttribute('title'));
        if (!label) continue;
        const href = el.getAttribute('href') ?? el.querySelector('a[href]')?.getAttribute('href');
        result.push({
            role, label,
            enabled: !el.matches(':disabled') && !el.closest('[aria-disabled=true]'),
            ...(href ? {href} : {}),
            description: clean(references(el, 'aria-describedby') || el.getAttribute('aria-description')),
            visible_text: shown,
        });
    }
    return result;
}"""


def observe_contact_scope(scope: Locator) -> list[ContactObservation]:
    """Read visible names, descriptions and links from an already selected profile scope."""
    if scope.count() != 1:
        raise ValueError("Select exactly one already visible contact scope.")
    return scope.evaluate(_OBSERVE_SCOPE)
