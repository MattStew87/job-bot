from pathlib import Path

from playwright.sync_api import Page

from jobbot.observation import fresh_receipt, observe, wait_for_verification

__all__ = ["fill", "fresh_receipt", "observe", "script_driven", "wait_for_verification"]

_TEXT_FIELDS = {"text", "email", "tel", "url", "number", "date", "textarea"}


def script_driven(page: Page) -> bool:
    """Identify pages whose executable behavior cannot be inspected in the native lane."""
    return page.evaluate(r"""() => {
        const executable = el => {
            const type = el.type.trim().toLowerCase().split(';')[0].trim();
            return !type || type === "module" || /(?:java|ecma)script/.test(type);
        };
        return [...document.scripts].some(executable) ||
            [...document.querySelectorAll('*')].some(el =>
                el.getAttributeNames().some(name => /^on[a-z]+$/i.test(name))
            );
    }""")


def _choice(question: dict, answer: str) -> dict:
    def normalize(value: str) -> str:
        return " ".join(value.casefold().split())

    matches = [
        option
        for option in question["options"]
        if option.get("enabled", True) and normalize(option["label"]) == normalize(answer)
    ]
    if len(matches) != 1 or not matches[0]["label"]:
        raise ValueError("The approved answer does not identify one available option")
    return matches[0]


def fill(
    page: Page,
    job: dict,
    answers: dict[str, str],
    *,
    pdf_path: Path | str | bytes | None = None,
    pdf_field: str | None = None,
    timeout_ms: int = 3000,
) -> dict:
    """Fill explicitly approved question keys and return a fresh observation."""
    if not isinstance(answers, dict) or any(
        not isinstance(key, str) or not isinstance(value, str) or not value.strip()
        for key, value in answers.items()
    ):
        raise ValueError("Approved answers need a question key and non-empty text")
    if type(timeout_ms) is not int or timeout_ms <= 0:
        raise ValueError("Fill timeout must be a positive integer")
    if (pdf_path is None) != (pdf_field is None):
        raise ValueError("A PDF upload needs both a document and an approved question key")
    if pdf_field in answers:
        raise ValueError("Use the document argument for the PDF field")

    state = observe(page, job)
    if state["status"] not in {"form", "ready"}:
        raise ValueError("The selected opening has no fillable application form")
    questions = state["questions"]
    by_key = {question["key"]: question for question in questions}
    keys = list(answers) + ([pdf_field] if pdf_field is not None else [])
    actions = []
    for key in keys:
        question = by_key.get(key)
        if (
            question is None
            or sum(item["key"] == key for item in questions) != 1
            or not question["enabled"]
            or not question["prompt"]
        ):
            raise ValueError("An approved question is unavailable or ambiguous")
        kind = question["kind"]
        selector = question["selector"]
        data = answers.get(key)
        if key == pdf_field and kind == "file":
            try:
                payload = pdf_path if isinstance(pdf_path, bytes) else Path(pdf_path).read_bytes()
            except OSError as error:
                raise ValueError("The approved PDF could not be read") from error
            if not payload.startswith(b"%PDF-"):
                raise ValueError("The approved document must be a PDF")
            data = {"name": "resume.pdf", "mimeType": "application/pdf", "buffer": payload}
        elif key != pdf_field and kind in {"select-one", "radio", "checkbox"}:
            option = _choice(question, data)
            selector = option.get("selector", selector)
            data = option["label"] if kind == "select-one" else option["value"]
        elif key == pdf_field or kind not in _TEXT_FIELDS:
            raise ValueError("This application control needs manual handling")
        actions.append((key, question, selector, data))

    for key, expected, selector, data in actions:
        element = page.locator(selector).element_handle(timeout=timeout_ms)
        try:
            current = observe(page, job)["questions"]
            matches = [question for question in current if question["key"] == key]
            if (
                len(matches) != 1
                or {**matches[0], "answered": expected["answered"], "invalid": expected["invalid"]}
                != expected
            ):
                raise ValueError("The application question changed since approval")
            kind = expected["kind"]
            if kind == "file":
                element.set_input_files(data, timeout=timeout_ms)
            elif kind == "select-one":
                element.select_option(label=data, timeout=timeout_ms)
            elif kind == "radio":
                element.check(timeout=timeout_ms)
            elif kind == "checkbox":
                element.set_checked(data == "true", timeout=timeout_ms)
            else:
                element.fill(data, timeout=timeout_ms)
        finally:
            element.dispose()
    return observe(page, job)
