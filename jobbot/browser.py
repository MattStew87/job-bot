"""A limited native HTML form lane. Complex pages stay with a single interactive owner."""

import re
import sys
from urllib.parse import urlsplit

import httpx
from playwright.sync_api import Error, sync_playwright

from . import applications as apps
from . import forms, jobs, knowledge
from .config import fingerprint
from .db import Problem, now, require, setting
from .intelligence import Deferred


def direct_request(route, **body):
    response = route.fetch(timeout=15000, max_redirects=0, max_retries=0, **body)
    status = response.status
    if 300 <= status < 400 or "text/html" not in response.headers.get("content-type", ""):
        route.abort()
    else:
        route.fulfill(response=response)
    return status


class Endpoint:
    def __init__(self, url, transport):
        self.url = url
        self.transport = transport
        self.deadline = 0
        self.loaded = False
        self.status = None
        self.upload = {}

    def handle(self, route):
        request = route.request
        if request.url == self.url and request.is_navigation_request() and not request.redirected_from:
            if request.method == "GET" and not self.loaded:
                self.loaded = True
                self.transport(route)
                return
            if request.method == "POST" and self.loaded and self.deadline > now():
                self.deadline = 0
                self.status = self.transport(route, **self.upload)
                return
        route.abort()


def field(q, *, guided=False):
    kind = q["kind"]
    return knowledge.Field(
        prompt=q["prompt"],
        description=q["description"],
        options=[x["label"] for x in q["options"] if x.get("enabled", True) and x["label"]],
        field=fingerprint(q["key"]),
        kind="text" if kind in {"tel", "email", "url", "number", "textarea"} else kind,
        input_type=kind if guided else "",
    )


def populate(store, lease, page, state, *, guided=False):
    job_id, token = lease["subject"], lease["token"]
    answers = {}
    unseen = set()
    inspected = {}
    fields = []
    pdf = None
    upload = None
    for _ in range(151 if guided else 5):
        batch = [q for q in state["questions"] if q["enabled"] and q["key"] not in unseen]
        if guided:
            require(
                state["status"] in {"form", "ready"} and state["verified"],
                "The employer page changed. Inspect the form in a connected browser.",
            )
            active = {q["key"]: q for q in state["questions"] if q["enabled"]}
            require(
                all(
                    key in active
                    and {k: v for k, v in active[key].items() if k not in {"answered", "invalid"}}
                    == prior
                    for key, prior in inspected.items()
                ),
                "A previously inspected question changed. Recheck the form interactively.",
            )
            # Filling one visible control may reveal more fields. Inspect before approving the next.
            batch = batch[:1]
        if not batch:
            break
        required = []
        keys = {}
        for q in batch:
            require(q["prompt"] and q["key"] not in unseen, "Field missing a label or repeated.")
            unseen.add(q["key"])
            if guided:
                inspected[q["key"]] = {k: v for k, v in q.items() if k not in {"answered", "invalid"}}
            if q["kind"] == "file" and re.fullmatch(
                r"(r[eé]sum[eé]|cv|curriculum vitae)( \(pdf\))?\s*\*?", q["prompt"], re.I
            ):
                require(not upload and not q["description"], "Check the required documents.")
                with store.tx(write=False) as db:
                    pdf = apps.resume_content(db, job_id, token)
                upload = q["key"]
            elif q["required"]:
                require(
                    q["kind"] not in {"file", "password", "combobox", "select-multiple", "search"},
                    "A required control needs interactive review.",
                )
                definition = field(q, guided=guided)
                required.append(definition)
                keys[definition.field] = q["key"]
            else:
                require(q["kind"] != "file", "Verify the employer's document upload field.")
                require(not q["answered"], "Review pre-filled optional fields.")
        current = {}
        if required:
            for result in apps.get_candidate_context(store, job_id, token, required):
                if "answer" in result:
                    fields.append(result["field"])
                    current[keys[result["field"]]] = result["answer"]
        if current or pdf is not None:
            state = forms.fill(
                page, lease["job"], current, pdf_path=pdf, pdf_field=upload if pdf else None
            )
            answers.update(current)
            pdf = None
    require(all(q["key"] in unseen for q in state["questions"] if q["enabled"]), "Form kept changing.")
    return state, answers, upload, fields


def validate_submission(page, state, target, answers, upload):
    submit = state["submit"]
    require(
        state["status"] == "ready" and submit and submit["ready"] and not state["receipt_signals"],
        "The employer form is incomplete or already shows a receipt.",
    )
    control = page.locator(submit["selector"])
    plan = control.evaluate("""el => {
        const form = el.form;
        return {
            action: el.hasAttribute('formaction') ? el.formAction : form.action,
            method: el.getAttribute('formmethod') || form.method,
            target: el.formTarget || form.target,
            multipart: (el.getAttribute('formenctype') || form.enctype) === 'multipart/form-data',
            names: [...form.elements].filter(c => !c.matches(':disabled') && c.name &&
                !(c.type === 'hidden' && /^(csrfmiddlewaretoken|csrf_token|_csrf|authenticity_token)$/i.test(c.name)))
                .map(c => c.name),
        }
    }""")
    require(
        plan["action"] == target
        and plan["method"] == "post"
        and plan["target"] in ("", "_self")
        and (not upload or plan["multipart"]),
        "Review the employer's submission endpoint.",
    )
    names = []
    for q in state["questions"]:
        if not q["enabled"]:
            continue
        names.extend([q["name"]] * (len(q["options"]) if q["kind"] == "radio" else 1))
        if q["key"] == upload:
            require(q["answered"], "Résumé is missing.")
        elif q["key"] in answers:
            value = answers[q["key"]]
            control_field = page.locator(q["selector"])
            if q["kind"] in {"radio", "select-one", "checkbox"}:
                option = next((o for o in q["options"] if o["label"] == value), None)
                require(option, "Approved option is missing.")
                if q["kind"] == "radio":
                    matches = page.locator(option["selector"]).is_checked()
                elif q["kind"] == "checkbox":
                    matches = control_field.is_checked() == (option["value"] == "true")
                else:
                    matches = control_field.input_value() == option["value"]
            else:
                matches = control_field.input_value() == value
            require(matches, "The form changed an approved response.")
        else:
            require(not q["required"] and not q["answered"], "Check the unanswered control.")
    require(sorted(names) == sorted(plan["names"]), "Review hidden or unrecognized form fields.")
    return control


def multipart(control, pdf):
    # Chromium omits file bytes from intercepted request.post_data_buffer.
    entries = control.evaluate("""el => [...new FormData(el.form, el)].map(([key,value]) =>
         [key, typeof value === 'string' ? value : {name:value.name,size:value.size}])""")
    files = []
    uploads = 0
    for name, value in entries:
        if isinstance(value, str):
            files.append((name, (None, value)))
        else:
            require(value == {"name": "resume.pdf", "size": len(pdf)}, "Re-check the file attachment.")
            uploads += 1
            files.append((name, ("resume.pdf", pdf, "application/pdf")))
    require(uploads == 1, "Could not verify the attached résumé.")
    request = httpx.Request("POST", control.page.url, files=files)
    body = request.read()
    return {
        "post_data": body,
        "headers": {"content-type": request.headers["content-type"], "content-length": str(len(body))},
    }


def run_page(store, lease, page, endpoint, wait_ms):
    job_id, job, token = lease["subject"], lease["job"], lease["token"]
    page.set_default_timeout(10000)
    response = page.goto(endpoint.url, wait_until="domcontentloaded", timeout=20000)
    require(response and response.ok, "The application page did not load.")
    state = forms.observe(page, job)
    if state["status"] in {"prior_application", "receipt"}:
        return (
            "prior_application",
            "The portal shows an earlier application. Verify its status before retrying.",
        )
    if state["status"] == "verification":
        forms.wait_for_verification(page, wait_ms)
        return "verification", ""
    if state["status"] == "review_terms":
        return (
            "technical",
            "Review the employer's submission terms in a connected browser. "
            "Get the owner's approval for any new commitments before submitting.",
        )
    if state["status"] == "access_restricted":
        return "restricted", "This platform requires interactive access."
    if state["status"] == "closed" and not re.search(
        r"(^|\.)(linkedin|indeed)\.", urlsplit(endpoint.url).hostname
    ):
        return "closed", "The selected employer page shows a closed opening."
    require(
        state["status"] in {"form", "ready"} and state["verified"] and state["route"] == "direct",
        "Verify the selected posting and locate its employer form.",
    )
    with store.tx(write=False) as db:
        posting = jobs.job_data(db, job_id)
        guided = setting(db, "guided", False)
    if guided and forms.script_driven(page):
        return (
            "technical",
            "The employer page uses executable scripts. Inspect the actual, conditional controls "
            "in a connected browser before filling or submitting this opening.",
        )
    normalize = knowledge.normalize
    require(
        state["description"]
        and normalize(state["description"]) == normalize(posting.get("description", "")),
        "Verify the current requirements against the saved posting.",
    )
    state, answers, upload, fields = populate(store, lease, page, state, guided=guided)
    with store.tx(write=False) as db:
        if knowledge.unanswered(db, job_id):
            return "questions", ""
    control = validate_submission(page, state, endpoint.url, answers, upload)
    if upload:
        with store.tx(write=False) as db:
            pdf = apps.resume_content(db, job_id, token)
        endpoint.upload = multipart(control, pdf)
    attempt = apps.reserve_submission(store, job_id, token, state["url"], fields, True)["attempt_id"]
    permission = apps.begin_dispatch(store, job_id, token, attempt)
    endpoint.deadline = permission["expires"]
    control.click()
    page.wait_for_load_state("domcontentloaded")
    after = forms.observe(page, job)
    if forms.fresh_receipt(state, after, response_status=endpoint.status):
        with store.tx() as db:
            apps.confirm(
                db,
                job_id,
                "browser",
                attempt,
                {"status": endpoint.status, "signals": after["receipt_signals"]},
                now(),
            )
        return None
    challenge = after["verification"] or forms.wait_for_verification(page, wait_ms)
    apps.record_submission_evidence(store, attempt, "verification" if challenge else "no_receipt")
    return None


def execute(store, lease, browser, *, transport=direct_request, wait_ms=15000):
    job_id, token = lease["subject"], lease["token"]
    with store.tx(write=False) as db:
        node = apps.lease_for(db, job_id, token)
        job, _ = apps.gate(db, job_id)
        require(node["route"] == "local", "Browser owned by another route.")
    endpoint = Endpoint(job.get("apply_url") or job["url"], transport)
    try:
        with browser.new_context(
            java_script_enabled=False, service_workers="block", accept_downloads=False
        ) as context:
            context.route("**/*", endpoint.handle)
            result = run_page(store, lease, context.new_page(), endpoint, wait_ms)
    except Deferred:
        with store.tx() as db:
            current = apps.lease_for(db, job_id, token)
            require(not jobs.outstanding(db, job_id), "Reconcile the existing attempt.")
            reset = setting(db, "usage_pause:" + current["run_id"], {}).get("resets_at")
            from . import graph

            graph.transition(
                db,
                current["id"],
                "ready",
                reason="Waiting for Codex usage.",
                due=max(now() + 60, reset or now() + 600),
            )
            db.execute("UPDATE applications SET stage='ready' WHERE job_id=?", (job_id,))
            db.execute("UPDATE runs SET used=used-1 WHERE id=?", (current["run_id"],))
        return apps.inspect_application(store, job_id)
    except (Error, ValueError) as exc:
        result = (
            "technical",
            str(exc)
            if isinstance(exc, Problem)
            else "Could not read the current form or verify its response.",
        )
    if result:
        with store.tx(write=False) as db:
            pending = jobs.outstanding(db, job_id)
        if pending and pending["state"] == "uncertain":
            apps.record_submission_evidence(store, pending["id"], "interrupted")
        elif not pending:
            apps.record_application_progress(store, job_id, token, *result)
    return apps.inspect_application(store, job_id)


def launch(store, lease):
    with sync_playwright() as engine:
        options = {"channel": "chrome"} if sys.platform == "win32" else {}
        try:
            browser = engine.chromium.launch(
                **options, args=["--disable-background-networking", "--no-first-run"]
            )
        except Error:
            return apps.record_application_progress(
                store, lease["subject"], lease["token"], "technical", "Unable to start a clean browser."
            )
        try:
            return execute(store, lease, browser)
        finally:
            browser.close()
