import base64
import json
import logging
import re
import secrets
from collections.abc import Callable, Iterator
from email import policy
from email.message import EmailMessage
from email.utils import getaddresses
from html.parser import HTMLParser
from threading import get_ident

import requests
from google.auth.exceptions import GoogleAuthError, TransportError
from google.auth.transport.requests import Request
from google.oauth2 import id_token
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow, WSGITimeoutError
from oauthlib.oauth2 import OAuth2Error

from . import mail_rules

READ_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
LABEL_SCOPE = "https://www.googleapis.com/auth/gmail.modify"
GRANTS = {READ_SCOPE: "gmail-read", SEND_SCOPE: "gmail-send", LABEL_SCOPE: "gmail-labels"}
_EMAIL_SCOPE = "https://www.googleapis.com/auth/userinfo.email"
_AUTH_URI = "https://accounts.google.com/o/oauth2/auth"
_TOKEN_URI = "https://oauth2.googleapis.com/token"
_API_ORIGIN = "https://gmail.googleapis.com"
_ME = "/gmail/v1/users/me"
_HTTP_TIMEOUT = 20
_MAX_BODY = 40_000
_MAX_PART = 2_000_000
_MAX_PDF_BYTES = 24_000_000
_ID = re.compile(r"[A-Za-z0-9_-]{1,200}")
_MESSAGE_ID = re.compile(r"<[^<>\s@]+@[^<>\s@]+>")
_HISTORY_ID = re.compile(r"[0-9]{1,30}")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]")
_SKIP_LABELS = {"SENT", "DRAFT", "SPAM", "TRASH"}


class GmailError(RuntimeError):
    def __init__(
        self, message: str, *, status: int | None = None, delivery_uncertain: bool = False
    ) -> None:
        super().__init__(message)
        self.status = status
        self.delivery_uncertain = delivery_uncertain


class _TimedRequest(Request):
    def __call__(self, *args, **kwargs):
        kwargs["timeout"] = _HTTP_TIMEOUT
        return super().__call__(*args, **kwargs)


class _DesktopFlow(InstalledAppFlow):
    def fetch_token(self, **kwargs):
        return super().fetch_token(timeout=_HTTP_TIMEOUT, **kwargs)

    def run_local_server(self, **kwargs):
        # These libraries log callback URLs and token responses at verbose levels.
        loggers = [
            logging.getLogger(name)
            for name in ("google_auth_oauthlib.flow", "requests_oauthlib.oauth2_session")
        ]
        current_thread = get_ident()

        def keep(record):
            return record.thread != current_thread

        for logger in loggers:
            logger.addFilter(keep)
        try:
            return super().run_local_server(**kwargs)
        finally:
            for logger in loggers:
                logger.removeFilter(keep)


def _scopes(scope: str) -> set[str]:
    if scope not in GRANTS:
        raise ValueError("Choose the Gmail read, labels or send scope.")
    return {scope, "openid", _EMAIL_SCOPE}


def _scope_set(granted) -> set[str]:
    scopes = set(granted.split() if isinstance(granted, str) else granted or ())
    if "email" in scopes:
        scopes.remove("email")
        scopes.add(_EMAIL_SCOPE)
    return scopes


def _expected_mailbox(value: str | None) -> str | None:
    if value is None:
        return None
    account = mail_rules.address(value)
    if not account or account != value.strip().lower():
        raise ValueError("Enter one Gmail account address.")
    return account


def desktop_client(saved: dict) -> dict:
    return {
        "installed": {
            "client_id": saved.get("client_id"),
            "client_secret": saved.get("client_secret"),
            "auth_uri": _AUTH_URI,
            "token_uri": _TOKEN_URI,
        }
    }


def authorize(
    client_config: dict,
    scope: str,
    save: Callable[[dict], None],
    *,
    mailbox: str | None = None,
) -> str:
    """Open Google consent for a single Gmail permission and return the verified account."""
    scopes = _scopes(scope)
    expected = _expected_mailbox(mailbox)
    config = client_config.get("installed")
    if not isinstance(config, dict) or not all(
        isinstance(config.get(key), str) and config[key] for key in ("client_id", "client_secret")
    ):
        raise ValueError("Use a Google OAuth client configured for a desktop application.")
    if config.get("auth_uri") not in {_AUTH_URI, "https://accounts.google.com/o/oauth2/v2/auth"}:
        raise ValueError("Use the Google desktop OAuth authorization URL.")
    if config.get("token_uri") != _TOKEN_URI:
        raise ValueError("Use the Google desktop OAuth token URL.")
    installed = {name: config[name] for name in ("client_id", "client_secret", "auth_uri", "token_uri")}
    nonce = secrets.token_urlsafe(32)
    try:
        flow = _DesktopFlow.from_client_config(
            {"installed": installed}, scopes=sorted(scopes), autogenerate_code_verifier=True
        )
        credentials = flow.run_local_server(
            host="127.0.0.1",
            port=0,
            timeout_seconds=180,
            authorization_prompt_message=None,
            success_message="The authorization response was received. Return to Job Bot.",
            prompt="consent select_account",
            nonce=nonce,
            **({"login_hint": expected} if expected else {}),
        )
        if _scope_set(credentials.granted_scopes or credentials.scopes) != scopes:
            raise GmailError("Google did not grant the requested Gmail permission separately.")
        if not credentials.refresh_token or not credentials.id_token:
            raise GmailError("Google did not return offline access and a verified Gmail account.")
        claims = id_token.verify_oauth2_token(
            credentials.id_token, _TimedRequest(), installed["client_id"]
        )
    except GmailError:
        raise
    except (
        GoogleAuthError,
        OAuth2Error,
        requests.RequestException,
        OSError,
        ValueError,
        Warning,
        WSGITimeoutError,
    ):
        raise GmailError(
            "Gmail authorization could not complete. Check consent and try again."
        ) from None
    account = mail_rules.address(claims.get("email", ""))
    if not account or claims.get("email_verified") is not True or claims.get("nonce") != nonce:
        raise GmailError("Google did not verify the Gmail account for this authorization.")
    if expected is not None and account != expected:
        raise GmailError("The authorized Gmail account does not match the configured account.")
    _save_credentials(credentials, account, save)
    return account


def _save_credentials(credentials: Credentials, mailbox: str, save: Callable[[dict], None]) -> None:
    value = json.loads(credentials.to_json(strip=["id_token"]))
    value["mailbox"] = mailbox
    save(value)


def connect(
    scope: str,
    load: Callable[[], dict | None],
    save: Callable[[dict], None],
    *,
    mailbox: str | None = None,
) -> "GmailClient":
    scopes = _scopes(scope)
    expected = _expected_mailbox(mailbox)
    saved = load()
    if not saved:
        raise GmailError("Gmail authorization is required for this permission.", status=401)
    account = mail_rules.address(saved.get("mailbox", ""))
    if (
        not account
        or (expected is not None and account != expected)
        or _scope_set(saved.get("scopes")) != scopes
        or saved.get("token_uri") != _TOKEN_URI
    ):
        raise GmailError("The stored Gmail account or permission does not match.", status=401)
    try:
        credentials = Credentials.from_authorized_user_info(saved, scopes=sorted(scopes))
    except (TypeError, ValueError):
        raise GmailError("Gmail authorization must be renewed.", status=401) from None

    def request(method: str, path: str, *, params: dict | None = None, json: dict | None = None) -> dict:
        if not credentials.valid:
            try:
                credentials.refresh(_TimedRequest())
            except GoogleAuthError as error:
                if isinstance(error, TransportError) or getattr(error, "retryable", False):
                    raise GmailError(
                        "Google authorization is temporarily unavailable.", status=503
                    ) from None
                raise GmailError("Gmail authorization must be renewed.", status=401) from None
            if _scope_set(credentials.granted_scopes or credentials.scopes) != scopes:
                raise GmailError("The Gmail token has unexpected permissions.", status=401)
            _save_credentials(credentials, account, save)
        sending = method == "POST"
        try:
            response = requests.request(
                method,
                _API_ORIGIN + path,
                params=params,
                json=json,
                headers={"Authorization": f"Bearer {credentials.token}"},
                timeout=_HTTP_TIMEOUT,
                allow_redirects=False,
            )
        except requests.Timeout:
            raise GmailError(
                "Gmail request timed out.", status=504, delivery_uncertain=sending
            ) from None
        except requests.RequestException:
            raise GmailError("Gmail is unavailable.", status=503, delivery_uncertain=sending) from None
        if response.status_code == 403 and method == "GET":
            try:
                reason = response.json()["error"]["errors"][0]["reason"]
            except (ValueError, KeyError, IndexError, TypeError):
                reason = None
            if reason in ("rateLimitExceeded", "userRateLimitExceeded"):
                raise GmailError("Gmail read rate limited.", status=429)
        if not 200 <= response.status_code < 300:
            uncertain = sending and (
                response.status_code in {408, 429}
                or response.status_code >= 500
                or 300 <= response.status_code < 400
            )
            raise GmailError(
                "Gmail rejected the request.", status=response.status_code, delivery_uncertain=uncertain
            )
        try:
            payload = response.json()
        except ValueError:
            raise GmailError("Gmail returned an invalid response.", delivery_uncertain=sending) from None
        if not isinstance(payload, dict):
            raise GmailError("Gmail returned an invalid response.", delivery_uncertain=sending)
        return payload

    return GmailClient(request, mailbox=account, scope=scope)


class _EmailHTML(HTMLParser):
    _blocks = {"p", "div", "br", "li", "tr", "table", "section", "h1", "h2", "h3", "h4", "blockquote"}
    _hidden = {"head", "script", "style", "template", "svg", "iframe", "blockquote"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.text: list[str] = []
        self.links: list[str] = []
        self._skip: list[str] = []
        self._anchors: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self._hidden or (
            tag == "div" and (self._skip or "gmail_quote" in (dict(attrs).get("class") or "").split())
        ):
            self._skip.append(tag)
        if self._skip:
            return
        if tag in self._blocks:
            self.text.append("\n")
        if tag == "a":
            url = dict(attrs).get("href") or ""
            self._anchors.append(url if re.fullmatch(r"https://[^\s<>]+", url, re.I) else "")

    def handle_endtag(self, tag):
        if self._skip:
            if tag == self._skip[-1]:
                self._skip.pop()
            return
        if tag == "a" and self._anchors:
            url = self._anchors.pop()
            if url:
                self.links.append(url)
        if tag in self._blocks:
            self.text.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.text.append(data)


def _headers(payload: dict) -> list[tuple[str, str]]:
    return [
        (entry["name"].lower(), re.sub(r"\r?\n[ \t]+", " ", entry["value"]))
        for entry in payload.get("headers", [])
        if isinstance(entry, dict)
        and isinstance(entry.get("name"), str)
        and isinstance(entry.get("value"), str)
    ]


def _header(headers: list[tuple[str, str]], name: str) -> str:
    values = [value for key, value in headers if key == name]
    return values[0] if len(values) == 1 else ""


_ALERT_PARENTS = {
    "notifications.joinhandshake.com": "joinhandshake.com",
    "g.joinhandshake.com": "joinhandshake.com",
    "hi.wellfound.com": "wellfound.com",
}


def _authenticated(headers: list[tuple[str, str]], sender: str, *, board=False) -> bool:
    domain = sender.rpartition("@")[2]
    if board:
        domain = _ALERT_PARENTS.get(domain, "")
    if not domain:
        return False
    results = [
        (index, value)
        for index, (name, value) in enumerate(headers)
        if name == "authentication-results" and re.match(r"^mx\.google\.com\s*;", value, re.I)
    ]
    if len(results) != 1:
        return False
    index, result = results[0]
    if len(result) > 8000:
        return False
    for name, value in reversed(headers[:index]):
        if name == "received":
            if not re.search(
                r"\bby mx\.google\.com\s+with\s+(?:ESMTPS?A?|SMTPS?|UTF8SMTPS)\b", value, re.I
            ):
                return False
            break
        if name not in {"received-spf", "x-received"}:
            return False
    else:
        return False
    without_comments = re.sub(
        r'(?i)(?<=\s)header\.b="[a-z0-9+/=]{1,128}"(?=\s|;|$)', "header.b=signature", result
    )
    without_comments = re.sub(
        r'(?i)(?<=\s)smtp\.mailfrom="[a-z0-9._+=-]{1,128}@[a-z0-9.-]{1,253}"(?=\s|;|$)',
        "smtp.mailfrom=mailbox",
        without_comments,
    )
    while (cleaned := re.sub(r"\([^()]*\)", " ", without_comments)) != without_comments:
        without_comments = cleaned
    if any(mark in without_comments for mark in ('"', "\\", "(", ")", "\r", "\n")):
        return False
    dmarc = [
        clause.strip() for clause in without_comments.split(";") if re.match(r"\s*dmarc\b", clause, re.I)
    ]
    return len(dmarc) == 1 and bool(
        re.fullmatch(rf"dmarc\s*=\s*pass\s+header\.from\s*=\s*{re.escape(domain)}", dmarc[0], re.I)
    )


def _body(payload: dict, depth: int = 0) -> tuple[str, list[str]]:
    if depth > 15 or payload.get("filename"):
        return "", []
    mime_type = payload.get("mimeType", "").split(";", 1)[0].lower()
    headers = _headers(payload)
    disposition = _header(headers, "content-disposition")
    if disposition.split(";", 1)[0].strip().lower() == "attachment":
        return "", []
    if mime_type.startswith("multipart/"):
        parts = [part for part in payload.get("parts", []) if isinstance(part, dict)]
        children = [_body(part, depth + 1) for part in parts[:100]]
        if mime_type == "multipart/alternative":
            chosen = next((text for text, _ in children if text), "")
            for part, (text, _) in zip(parts, children, strict=False):
                if text and part.get("mimeType") == "text/plain":
                    chosen = text
                    break
            return chosen, list(dict.fromkeys(link for _, links in children for link in links))
        return (
            "\n".join(text for text, _ in children if text)[:_MAX_PART],
            list(dict.fromkeys(link for _, links in children for link in links))[:100],
        )
    if mime_type not in {"text/plain", "text/html"}:
        return "", []
    blob = payload.get("body", {}).get("data", "")
    if not isinstance(blob, str) or len(blob) > _MAX_PART:
        return "", []
    charset = re.search(r"""\bcharset\s*=\s*['"]?([\w-]+)""", _header(headers, "content-type"), re.I)
    try:
        raw = base64.b64decode(blob + "=" * (-len(blob) % 4), altchars=b"-_", validate=True)
    except ValueError:
        return "", []
    try:
        text = raw.decode(charset[1] if charset else "utf-8", errors="replace")
    except LookupError:
        text = raw.decode("utf-8", errors="replace")
    text = _CONTROL.sub("", text).replace("\r\n", "\n").replace("\r", "\n")
    if mime_type == "text/plain":
        return text, []
    parser = _EmailHTML()
    parser.feed(text)
    parser.close()
    return "".join(parser.text), parser.links[:100]


def _opaque_id(value, pattern: re.Pattern = _ID) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError("Gmail returned an invalid identifier.")
    return value


def _normalize_message(
    message: dict, *, redact_verification: bool = True, mailbox: str | None = None
) -> dict | None:
    labels = message.get("labelIds", [])
    if _SKIP_LABELS.intersection(labels):
        return None
    try:
        message_id = _opaque_id(message.get("id"))
        thread_id = _opaque_id(message.get("threadId"))
        received_at = int(_opaque_id(message.get("internalDate"), _HISTORY_ID)) // 1000
        payload = message["payload"]
        headers = _headers(payload)
        sender = mail_rules.address(_header(headers, "from"))
        if sender and sender == mailbox:
            return None
        subject = _CONTROL.sub("", _header(headers, "subject")).replace("\n", " ").replace("\r", " ")
        body, links = _body(payload)
        delivered_to = next((value for name, value in headers if name == "delivered-to"), "")
        recipient = mail_rules.address(_header(headers, "to"))
        internet_id = _header(headers, "message-id").strip()
        verification = mail_rules.contains_verification(subject, body + "\n" + "\n".join(links))
        redacted_interview = False
        if verification and redact_verification:
            redacted_interview = mail_rules.interview_notice(subject, body)
            subject, body, links = "Verification message", "", []
        normalized = {
            "id": message_id,
            "thread_id": thread_id,
            "sender": sender,
            "recipient": recipient,
            "delivered_to": mail_rules.address(delivered_to),
            "subject": subject[:1000],
            "body": body[:_MAX_BODY],
            "received_at": received_at,
            "sender_verified": _authenticated(headers, sender),
            "verification": verification,
        }
        if not normalized["sender_verified"] and _authenticated(headers, sender, board=True):
            normalized["alert_verified"] = True
        if redacted_interview:
            normalized["interview_notice"] = True
        if mailbox and normalized["delivered_to"] == mailbox and recipient != mailbox:
            recipients = getaddresses([_header(headers, "to"), _header(headers, "cc")], strict=True)
            if any(mail_rules.address(addr) == mailbox for _, addr in recipients):
                normalized["group_recipient"] = mailbox
        if links:
            normalized["links"] = mail_rules.alert_links({**normalized, "links": links})
        if _MESSAGE_ID.fullmatch(internet_id):
            normalized["internet_message_id"] = internet_id
        reply = _header(headers, "in-reply-to").strip()
        if _MESSAGE_ID.fullmatch(reply):
            normalized["in_reply_to"] = reply
        return normalized
    except (AttributeError, KeyError, TypeError, ValueError):
        raise GmailError("Gmail returned an invalid message.") from None


def parse_message(message: dict, *, mailbox: str | None = None) -> dict | None:
    """Parse Gmail's full-format message for persistence."""
    return _normalize_message(message, mailbox=mailbox)


def _items(payload: dict, key: str) -> list[dict]:
    values = payload.get(key, [])
    if not isinstance(values, list) or any(not isinstance(value, dict) for value in values):
        raise GmailError("Gmail returned an invalid page.")
    return values


def _page_token(payload: dict) -> str | None:
    token = payload.get("nextPageToken")
    if token is not None and (not isinstance(token, str) or not token or len(token) > 4096):
        raise GmailError("Gmail returned an invalid page token.")
    return token


def _history_id(payload: dict) -> str:
    try:
        return _opaque_id(payload.get("historyId"), _HISTORY_ID)
    except ValueError:
        raise GmailError("Gmail returned an invalid mailbox checkpoint.") from None


def _history_messages(page: dict) -> Iterator[dict]:
    for record in _items(page, "history"):
        for event, relevant_labels in (
            ("messagesAdded", None),
            ("labelsAdded", {"INBOX"}),
            ("labelsRemoved", {"SPAM", "TRASH"}),
        ):
            for change in _items(record, event):
                if relevant_labels is None or relevant_labels.intersection(change.get("labelIds", [])):
                    entry = change.get("message")
                    if not isinstance(entry, dict):
                        raise GmailError("Gmail returned an invalid history entry.")
                    yield entry


class GmailClient:
    """An explicitly scoped Gmail adapter. The caller owns credential and page persistence."""

    def __init__(
        self, request: Callable[..., dict], mailbox: str | None = None, *, scope: str = READ_SCOPE
    ) -> None:
        _scopes(scope)
        self._request = request
        self.mailbox = _expected_mailbox(mailbox)
        self._scope = scope

    def label_ids(self):
        if self._scope != LABEL_SCOPE:
            raise GmailError("Gmail label access required.", status=403)
        result = self._request("GET", _ME + "/labels")
        return {
            item["name"].casefold(): _opaque_id(item["id"])
            for item in _items(result, "labels")
            if item.get("type") == "user" and isinstance(item.get("name"), str)
        }

    def add_label(self, mid, name, known, check):
        if self._scope != LABEL_SCOPE:
            raise GmailError("Gmail label access required.", status=403)
        mid = _opaque_id(mid)
        key = name.casefold()
        if key not in known:
            check()
            created = self._request("POST", _ME + "/labels", json={"name": name})
            label_id = _opaque_id(created.get("id"))
            if created.get("name") != name or created.get("type") not in (None, "user"):
                raise GmailError("Unexpected Gmail label.")
            if created.get("type") is None and self.label_ids().get(key) != label_id:
                raise GmailError("Gmail label not verified.")
            known[key] = label_id
        check()
        result = self._request(
            "POST", _ME + "/messages/" + mid + "/modify", json={"addLabelIds": [known[key]]}
        )
        if result.get("id") != mid:
            raise GmailError("Unexpected Gmail message.")

    def _read(self, endpoint: str, **params) -> dict:
        if self._scope != READ_SCOPE:
            raise GmailError("Gmail read authorization is required.", status=403)
        return self._request("GET", _ME + endpoint, params=params or None)

    def _raw_message(self, message_id: str) -> dict | None:
        message_id = _opaque_id(message_id)
        try:
            raw = self._read("/messages/" + message_id, format="full")
        except GmailError as error:
            if error.status == 404:
                return None
            raise
        if raw.get("id") != message_id:
            raise GmailError("Gmail returned an unexpected message.")
        return raw

    def _get_message(self, message_id: str, *, redact_verification: bool = True) -> dict | None:
        raw = self._raw_message(message_id)
        if raw is None:
            return None
        return _normalize_message(raw, redact_verification=redact_verification, mailbox=self.mailbox)

    def get_message(self, message_id: str) -> dict | None:
        return self._get_message(message_id)

    def recent_alert_candidates(self, since: int, label: str) -> list[dict]:
        """A bounded repair read independent of the normal incremental history cursor."""
        self._initial_cursor()
        query = (
            f"after:{since} in:inbox "
            "{from:linkedin.com from:wellfound.com from:indeed.com from:joinhandshake.com "
            'subject:"job alert" subject:"new jobs" subject:"recommended jobs"}'
        )
        page = self._read("/messages", q=query, maxResults=50, includeSpamTrash=False)
        ids = dict.fromkeys(_opaque_id(item.get("id")) for item in _items(page, "messages"))
        if not ids:
            return []
        labels = {
            _opaque_id(item.get("id"))
            for item in _items(self._read("/labels"), "labels")
            if item.get("type") == "user" and str(item.get("name")).casefold() == label.casefold()
        }
        candidates = []
        for mid in ids:
            raw = self._raw_message(mid)
            if raw is None or "INBOX" not in raw.get("labelIds", []):
                continue
            if message := _normalize_message(raw, mailbox=self.mailbox):
                message["alert_labeled"] = not labels.isdisjoint(raw["labelIds"])
                candidates.append(message)
        return candidates

    def verification_code(self, message_id: str, **criteria) -> str | None:
        message = self._get_message(message_id, redact_verification=False)
        return mail_rules.verification_code(message, **criteria) if message else None

    def _initial_cursor(self) -> dict:
        profile = self._read("/profile")
        if self.mailbox and mail_rules.address(profile.get("emailAddress", "")) != self.mailbox:
            raise GmailError("Gmail returned a different account.", status=403)
        return self._cursor("initial", _history_id(profile), None)

    def _cursor(self, phase: str, history_id: str, token: str | None) -> dict:
        return {"phase": phase, "history_id": history_id, "page_token": token, "mailbox": self.mailbox}

    def sync(
        self, cursor: dict | None = None, *, page_size: int = 50, since: int | None = None
    ) -> Iterator[tuple[list[dict], dict]]:
        """Yield messages and the checkpoint that commits them as a unit."""
        if type(page_size) is not int or not 1 <= page_size <= 500:
            raise ValueError("Gmail page size must be between 1 and 500.")
        if since is not None and (type(since) is not int or since < 0):
            raise ValueError("Invalid Gmail recovery date.")
        if cursor is None:
            state = self._initial_cursor()
        else:
            if (
                not isinstance(cursor, dict)
                or cursor.get("phase") not in {"initial", "history"}
                or cursor.get("mailbox") != self.mailbox
            ):
                raise ValueError("Invalid Gmail cursor for this account.")
            _opaque_id(cursor.get("history_id"), _HISTORY_ID)
            token = cursor.get("page_token")
            if token is not None and (not isinstance(token, str) or not token or len(token) > 4096):
                raise ValueError("Invalid Gmail cursor page token.")
            state = cursor

        recovered = False
        while True:
            phase, anchor, token = state["phase"], state["history_id"], state.get("page_token")
            params = {"maxResults": page_size}
            if token:
                params["pageToken"] = token
            try:
                if phase == "initial":
                    if since is not None:
                        params["q"] = f"after:{since}"
                    page = self._read("/messages", includeSpamTrash=False, **params)
                    entries = _items(page, "messages")
                else:
                    page = self._read("/history", startHistoryId=anchor, **params)
                    entries = _history_messages(page)
            except GmailError as error:
                if recovered:
                    raise
                if phase == "history" and error.status == 404:
                    state = self._initial_cursor()
                elif token and error.status == 400:
                    state = self._cursor(phase, anchor, None)
                else:
                    raise
                recovered = True
                continue
            next_token = _page_token(page)
            if next_token and next_token == token:
                raise GmailError("Gmail did not advance the page token.")
            if phase == "initial":
                state = self._cursor("initial" if next_token else "history", anchor, next_token)
                if not next_token:
                    state["history_pending"] = True
            elif next_token:
                state = self._cursor("history", anchor, next_token)
            else:
                advanced = _history_id(page)
                if int(advanced) < int(anchor):
                    raise GmailError("Gmail returned an older mailbox checkpoint.")
                state = self._cursor("history", advanced, None)

            try:
                ids = dict.fromkeys(_opaque_id(entry.get("id")) for entry in entries)
            except ValueError:
                raise GmailError("Gmail returned an invalid message identifier.") from None
            messages = []
            for message_id in ids:
                message = self.get_message(message_id)
                if message is not None:
                    messages.append(message)
            yield messages, state.copy()
            if phase == "history" and not next_token:
                return

    def send(
        self,
        *,
        recipient: str,
        subject: str,
        body: str,
        thread_id: str | None = None,
        in_reply_to: str | None = None,
        internet_message_id: str | None = None,
        references: str | None = None,
        attachments: list[tuple[str, bytes]] | None = None,
    ) -> dict:
        """Submit the approved MIME message once and return Gmail acceptance IDs."""
        if self._scope != SEND_SCOPE:
            raise GmailError("Gmail send authorization is required.", status=403)
        recipient = _expected_mailbox(recipient)
        if not recipient or not isinstance(subject, str) or not isinstance(body, str):
            raise ValueError("A recipient, subject and message body are required.")
        if _CONTROL.search(subject) or "\r" in subject or "\n" in subject:
            raise ValueError("The email subject contains an invalid character.")
        if thread_id is not None:
            _opaque_id(thread_id)
            if not in_reply_to or not _MESSAGE_ID.fullmatch(in_reply_to):
                raise ValueError("A threaded reply requires the original Message-ID.")
        elif in_reply_to is not None or references is not None:
            raise ValueError("Reply headers require a Gmail thread.")

        mime = EmailMessage(policy=policy.SMTP)
        mime["To"] = recipient
        if self.mailbox:
            mime["From"] = self.mailbox
        mime["Subject"] = subject
        if internet_message_id is not None:
            if not _MESSAGE_ID.fullmatch(internet_message_id):
                raise ValueError("The Message-ID header is invalid.")
            mime["Message-ID"] = internet_message_id
        if in_reply_to:
            reference_ids = references.split() if references else []
            if (references and ("\n" in references or "\r" in references)) or any(
                not _MESSAGE_ID.fullmatch(value) for value in reference_ids
            ):
                raise ValueError("The email References header is invalid.")
            mime["In-Reply-To"] = in_reply_to
            mime["References"] = " ".join(dict.fromkeys([*reference_ids, in_reply_to]))
        mime.set_content(body)
        total_bytes = 0
        for filename, data in attachments or ():
            if (
                not isinstance(filename, str)
                or not filename.lower().endswith(".pdf")
                or len(filename) > 200
                or "/" in filename
                or "\\" in filename
                or _CONTROL.search(filename)
                or "\r" in filename
                or "\n" in filename
                or not isinstance(data, bytes)
                or not data.startswith(b"%PDF-")
            ):
                raise ValueError("Only PDFs with plain filenames can be attached.")
            total_bytes += len(data)
            if total_bytes > _MAX_PDF_BYTES:
                raise ValueError("The email attachments exceed the size limit.")
            mime.add_attachment(data, maintype="application", subtype="pdf", filename=filename)
        request = {"raw": base64.urlsafe_b64encode(mime.as_bytes()).decode("ascii")}
        if thread_id is not None:
            request["threadId"] = thread_id

        result = self._request("POST", _ME + "/messages/send", json=request)
        try:
            return {"id": _opaque_id(result.get("id")), "thread_id": _opaque_id(result.get("threadId"))}
        except (AttributeError, ValueError):
            raise GmailError(
                "Gmail did not return delivery evidence.", delivery_uncertain=True
            ) from None
