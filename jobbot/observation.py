import re
import unicodedata
from urllib.parse import parse_qs, urljoin, urlsplit

from playwright.sync_api import Page, TimeoutError

_VISIBLE = """el => {
    if (!el.getClientRects().length || el.closest('[hidden], [inert]')) return false;
    return el.checkVisibility({opacityProperty: true, visibilityProperty: true});
}"""
_RECOMMENDATIONS = (
    "[data-recommended-jobs], [data-related-jobs], "
    "[data-job-results], .jobs-search-results-list, .similar-jobs, "
    "[aria-label*='recommended' i], [aria-label*='similar jobs' i], "
    "[aria-label*='related jobs' i], [aria-label*='job results' i]"
)
_RELATED = "aside, nav, footer, " + _RECOMMENDATIONS
_RELEVANT = r"""el => {
    if (!VISIBLE(el) || el.closest(RELATED)) return false;
    const headings = 'h1, h2, h3, h4, [role=heading]';
    for (let region = el; region && region !== document.body; region = region.parentElement) {
        if (!region.matches('section, article, [role=region], [role=list]')) continue;
        const heading = [...region.children].find(child => child.matches(headings));
        if (/^(?:similar jobs|recommended (?:jobs|for you)|related (?:jobs|openings)|jobs you may like)\b/i
                .test(heading?.innerText.trim() ?? '')) return false;
    }
    return true;
}""".replace("VISIBLE", f"({_VISIBLE})").replace("RELATED", repr(_RELATED))
_VERIFICATION = r"""root => {
    const relevant = RELEVANT;
    const code = [...root.querySelectorAll('input:not([type=hidden])')].find(el => {
        if (!relevant(el)) return false;
        const label = [
            el.name, el.id, el.placeholder, el.getAttribute('aria-label'),
            ...[...el.labels].map(x => x.innerText),
        ].join(' ');
        return el.autocomplete === 'one-time-code' ||
            /\b(?:verification[\s_-]*(?:code|pin)|(?:email|sms|security|confirmation)[\s_-]*code|otp)\b/i.test(label);
    });
    const messages = [...root.querySelectorAll(
        'h1, h2, h3, p, [role=alert], [role=dialog], [data-verification]'
    )].filter(relevant).map(el => el.innerText).join(' ');
    const captcha = [...root.querySelectorAll(
        'iframe[title*="captcha" i], [data-captcha-challenge]'
    )].some(relevant);
    if (captcha || /\b(?:complete the captcha|verify (?:that )?you are human)\b/i.test(messages)) {
        return {kind: 'captcha', input_visible: false};
    }
    const prompt = /\b(?:enter|provide|type)\b[^.?!]{0,50}\b(?:verification|security|email|sms|one-time) (?:code|pin)\b/i;
    if (!code && !prompt.test(messages)) return null;
    const context = (code?.closest('form, [role=dialog]')?.innerText ?? messages) + ' ' + (code?.name ?? '');
    let kind = 'code';
    if (/\b(?:sms|text message|mobile phone)\b/i.test(context)) kind = 'sms';
    else if (/\b(?:email|e-mail|inbox)\b/i.test(context)) kind = 'email';
    return {kind, input_visible: Boolean(code)};
}""".replace("RELEVANT", _RELEVANT)

_SNAPSHOT = (
    r"""({company, title}) => {
    const relevant = RELEVANT;
    const clean = text => (text || '').replace(/\s+/g, ' ').trim();
    const normalize = text => clean(text).normalize('NFKC').toLowerCase();
    const matching = (root, selector) => Array.from(root.querySelectorAll(selector)).filter(relevant);
    const text = el => clean(el.innerText ?? el.value);
    const path = el => {
        const parts = [];
        for (let node = el; node; node = node.parentElement) {
            const index = Array.from(node.parentElement?.children ?? [node]).indexOf(node) + 1;
            parts.unshift(node.localName + ':nth-child(' + index + ')');
        }
        return parts.join(' > ');
    };
    const refs = (el, attribute) => clean(el.getAttribute(attribute)).split(' ')
        .map(id => document.getElementById(id)).filter(Boolean);
    const labelText = el => {
        const copy = el.cloneNode(true);
        copy.querySelectorAll('input,select,textarea,button,[hidden],style,script').forEach(c => c.remove());
        return clean(copy.textContent);
    };
    const label = el => clean(refs(el, 'aria-labelledby').map(labelText).join(' ')) ||
        clean(el.getAttribute('aria-label')) ||
        clean(Array.from(el.labels ?? []).filter(relevant).map(labelText).join(' '));
    const unique = list => [...new Set(list.filter(Boolean))];
    const bound = new Set();
    const details = (wrapper, reviewed) => [...wrapper.childNodes].flatMap(node => {
        if (node.nodeType === Node.TEXT_NODE) {
            if (reviewed) bound.add(node);
            return clean(node.textContent);
        }
        if (node.nodeType !== Node.ELEMENT_NODE || !relevant(node) ||
            node.matches('legend, label, input, select, textarea, button, [role=option]')) return [];
        if (node.querySelector('label, input, select, textarea, button')) return details(node, reviewed);
        if (reviewed) bound.add(node);
        return text(node);
    });

    const selected = matching(document,
        '[data-selected-posting], [data-job-detail], [itemtype$="/JobPosting"], ' +
        '.jobs-search__job-details--container, .jobs-details, #jobsearch-ViewjobPaneWrapper, ' +
        '.jobsearch-JobComponent, [data-testid="jobsearch-JobComponent"]'
    ).filter((el, _, list) => !list.some(parent => parent !== el && parent.contains(el)));
    const dialogs = matching(document, 'dialog[open], [role=dialog][aria-modal=true]');
    const mains = matching(document, 'main, [role=main]');
    const root = selected[0] ?? (mains.length === 1 ? mains[0] : document.body);
    const formRoot = dialogs.length === 1 ? dialogs[0] : root;
    const postingArticles = matching(root, 'article').filter(article =>
        matching(article, ':scope > h1, :scope > h2, :scope > header h1, :scope > header h2').length);
    const ambiguous = selected.length > 1 || dialogs.length > 1 ||
        (!selected.length && (mains.length > 1 || postingArticles.length > 1));
    const companySelector = '[itemprop=hiringOrganization], [data-company], [data-testid="company-name"], ' +
        '[data-testid="inlineHeader-companyName"], .job-details-jobs-unified-top-card__company-name, ' +
        '.jobs-unified-top-card__company-name, .topcard__org-name-link';
    const companies = matching(root, companySelector);
    const candidateCompanies = companies.length ? companies : matching(root, 'header, p, span, a, h2, h3, div');
    const companyMatch = candidateCompanies.some(el =>
        normalize(text(el)) === company || normalize(el.dataset.company) === company);
    const titles = matching(root, 'h1, h2, h3, [data-job-title], [itemprop=title], [role=heading], ' +
        '.job-details-jobs-unified-top-card__job-title, .jobs-unified-top-card__job-title, .top-card-layout__title');
    const titleMatch = titles.some(el => normalize(text(el)) === title || normalize(el.dataset.jobTitle) === title);
    const conflictingTitle = titles.some(el =>
        el.matches('h1, [data-job-title], [itemprop=title]') &&
        !/^(?:(?:job )?application|apply(?: for this (?:job|position))?|application submitted|thank you|sign in)$/i.test(text(el)) &&
        !/^(?:thank you|thanks) for applying\b/i.test(text(el)) &&
        normalize(text(el)) !== 'apply for ' + title &&
        normalize(text(el)) !== title && normalize(el.dataset.jobTitle) !== title
    );
    const idNodes = [root, ...matching(root, '[data-selected-job-id], [data-posting-id], [data-indeed-apply-jobid]')];
    const postingIds = unique(idNodes.map(el =>
        el.dataset.selectedJobId ?? el.dataset.postingId ?? el.dataset.jobId ?? el.dataset.indeedApplyJobid));
    const canonical = clean(document.querySelector('link[rel=canonical]')?.getAttribute('href'));
    const controls = matching(formRoot, 'input, textarea, select, button, a[href], [role=button], [role=combobox]');
    const verification = VERIFICATION;
    const formVerification = verification(formRoot) || (formRoot !== root && verification(root));
    const outsideQuestion = node => !node.closest('[data-job-description], [itemprop=description], fieldset');
    const messages = unique(
        [root, formRoot].flatMap(el => matching(el,
            'h1, h2, h3, p, [role=alert], [role=status], [data-application-receipt], [data-application-error]'
        ).filter(outsideQuestion).map(text))
    );
    const notices = unique([root, formRoot].flatMap(el =>
        matching(el, 'div, span, strong, li, button, small').filter(node =>
            outsideQuestion(node) && !node.querySelector('aside, form, fieldset, section, [data-job-description]')
        ).map(text)));
    const descriptions = matching(root, '[itemprop=description], [data-job-description], #job-details, #jobDescriptionText');

    const typeOf = el => el.matches('[role=combobox]:not(select)') ? 'combobox' : el.type || el.localName;
    const questionTypes = new Set([
        'text', 'email', 'tel', 'url', 'number', 'date', 'textarea', 'select-one', 'select-multiple',
        'radio', 'checkbox', 'file', 'combobox', 'search', 'password',
    ]);
    const fields = controls.filter(el => questionTypes.has(typeOf(el)));
    const finalLabel = /^(?:(?:submit|send)(?: (?:my |your |the )?application)?|apply now)$/i;
    const relevantForms = new Set(fields.map(el => el.form).filter(Boolean));
    const submits = controls.filter(el => {
        if (!el.form || el.type !== 'submit') return false;
        const name = label(el) || text(el);
        if (!finalLabel.test(name) || /^apply now$/i.test(name)) return false;
        if (/^(?:submit|send)$/i.test(name) && !relevantForms.has(el.form) &&
            !el.form.matches('[data-application-form]')) return false;
        return true;
    });
    const applicationRoots = matching(formRoot,
        '[data-application-form], #application-form, form[aria-label*="application" i], form[action*="/apply"]');
    const applicationForm = submits.length === 1 ? submits[0].form : null;
    const applicationFields = applicationForm ? fields.filter(el => el.form === applicationForm) :
        fields.filter(el => dialogs.length === 1 || applicationRoots.some(form => form.contains(el)));
    const seen = new Set();
    const questions = [];
    for (const el of applicationFields) {
        if (seen.has(el)) continue;
        const kind = typeOf(el);
        const fieldset = el.closest('fieldset, [role=group], [role=radiogroup]');
        const wrapper = fieldset || el.closest('[data-question], .application-question');
        const legend = fieldset?.querySelector(':scope > legend');
        const groupPrompt = (legend && relevant(legend) && text(legend)) ||
            (fieldset && label(fieldset)) || '';
        const radio = kind === 'radio' && el.name ? applicationFields.filter(other =>
            typeOf(other) === 'radio' && other.name === el.name && other.form === el.form
        ) : [el];
        radio.forEach(input => seen.add(input));
        const individualLabel = label(el);
        const prompt = kind === 'radio' ? groupPrompt :
            unique([groupPrompt, individualLabel || clean(el.placeholder)]).join(' / ');
        const enabled = input => !input.matches(':disabled') && !input.closest('[aria-disabled=true]');
        const required = [fieldset, ...radio].filter(Boolean).some(input =>
            input.required || input.getAttribute('aria-required') === 'true'
        );
        const editable = radio.some(input => enabled(input) && !input.readOnly);
        const reviewed = required && editable;
        const description = unique([
            ...[wrapper, ...radio].filter(Boolean).flatMap(input =>
                [...refs(input, 'aria-describedby'), ...refs(input, 'aria-details')].map(text)),
            ...(wrapper ? details(wrapper, reviewed) : []),
        ]).join(' ');
        if (reviewed && legend && groupPrompt === text(legend)) bound.add(legend);
        for (const input of radio) {
            bound.add(input);
            for (const caption of input.labels ?? []) {
                if (label(input) === labelText(caption)) bound.add(caption);
            }
        }
        let options = [];
        if (kind === 'radio') {
            options = radio.map(input => ({
                label: label(input), value: input.value, selector: path(input), enabled: enabled(input),
            }));
        } else if (el instanceof HTMLSelectElement) {
            options = [...el.options].filter(option => !option.hidden && !option.closest('[hidden]')).map(option => ({
                label: clean(option.label), value: option.value,
                enabled: !option.disabled && !option.closest('optgroup[disabled]'),
            }));
        } else if (kind === 'checkbox') {
            options = [{label: 'Yes', value: 'true'}, {label: 'No', value: 'false'}];
        } else if (kind === 'combobox') {
            options = refs(el, 'aria-controls').flatMap(list => matching(list, '[role=option]')).map(option => ({
                label: text(option), value: option.dataset.value || text(option),
                enabled: option.getAttribute('aria-disabled') !== 'true',
            }));
        }
        const answered = kind === 'radio' ? radio.some(input => input.checked) :
            kind === 'checkbox' ? el.checked :
            kind === 'select-one' ? Boolean(clean(el.value) && options.some(option => option.enabled && option.value === el.value)) :
            kind === 'combobox' ? Boolean(el.value && el.getAttribute('aria-invalid') !== 'true') :
            Boolean(clean(el.value));
        questions.push({
            kind, prompt, description, options, required, answered,
            enabled: editable,
            selector: path(el), name: clean(el.name || el.id),
            invalid: radio.some(input => input.getAttribute('aria-invalid') === 'true' ||
                (answered && input.validity && !input.validity.valid)),
        });
    }
    const apply = controls.map(el => {
        const name = label(el) || text(el);
        return {label: name, url: el.getAttribute('href') || el.dataset.applyUrl || '',
            platform: Boolean(el.closest('[data-platform-apply], .indeed-apply-button, #indeedApplyButton, [data-indeed-apply-jobid]'))};
    }).filter(control => /^(?:(?:easy|quick|indeed) apply|apply(?: now| for this (?:job|position)| (?:on|at) (?:the )?(?:company|employer)(?:'s)? (?:site|website)| externally)?|continue to application)$/i.test(control.label));
    const submit = submits.length === 1 ? submits[0] : null;
    const reviewTerms = () => {
        if (!applicationForm) return false;
        const navigation = /^(?:review|back|next|cancel|(?:job )?application|apply for this (?:job|position))$/i;
        const hint = /^(?:\*|fields marked with (?:\*|an asterisk) are required\.?)$/i;
        const statusLink = /^already applied\?(?: check (?:your )?(?:application )?status(?: here)?\.?)?$/i;
        if (finalLabel.test(text(submit))) bound.add(submit);
        for (const section of descriptions) {
            if (!section.contains(applicationForm) && !applicationForm.contains(section)) bound.add(section);
        }
        const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        for (let node; (node = walker.nextNode());) {
            const value = clean(node.textContent);
            if (!value) continue;
            let ancestor = node;
            while (ancestor && !bound.has(ancestor)) ancestor = ancestor.parentElement;
            if (ancestor) continue;
            let el = node.parentElement;
            while (el && getComputedStyle(el).display === 'contents') el = el.parentElement;
            if (!el?.checkVisibility({opacityProperty: true, visibilityProperty: true})) continue;
            if (!applicationForm.contains(node) && el.closest(RECOMMENDATIONS)) continue;
            if ([company, title, 'apply for ' + title].includes(normalize(value))) continue;
            if (navigation.test(value) || hint.test(value) || statusLink.test(value)) continue;
            return true;
        }
        return false;
    };
    return {
        titleMatch, companyMatch, conflictingTitle, ambiguous, postingIds, canonical, apply, messages, notices,
        review_terms: reviewTerms(),
        description: descriptions.map(text).join('\n\n'),
        verification: formVerification || null,
        questions, ambiguous_form: submits.length > 1 || (!applicationForm && applicationRoots.length > 1),
        submit: submit ? {
            label: label(submit) || text(submit), selector: path(submit),
            enabled: !submit.matches(':disabled') && !submit.closest('[aria-disabled=true], [aria-busy=true]') &&
                getComputedStyle(submit).pointerEvents !== 'none',
            valid: [...submit.form.elements].every(el => !el.willValidate || el.validity.valid),
        } : null,
        invalid: Boolean(matching(formRoot, '[aria-invalid=true], [data-application-error]').length),
        active_form: Boolean(submits.length || applicationRoots.length || applicationFields.length),
        visible_fields: fields.length,
    };
}""".replace("RELEVANT", _RELEVANT)
    .replace("VERIFICATION", _VERIFICATION)
    .replace("RECOMMENDATIONS", repr(_RECOMMENDATIONS))
)

_ACCESS = re.compile(
    r"^(?:(?:403\s*[:–-]?\s*)?access denied|forbidden|(?:please )?sign in to (?:continue|apply|view this job)"
    r"|(?:you (?:must|need to) )?(?:log|sign) in(?: to (?:continue|apply))?"
    r"|(?:this (?:job|page) is )?(?:unavailable|not available) in your (?:country|region)"
    r"|(?:too many requests|request blocked)|verify (?:that )?you are human)\b",
    re.I,
)
_CLOSED = re.compile(
    r"^(?:(?:this|the) (?:job(?: posting)?|position|role|opening) (?:is|has) "
    r"(?:closed|been closed|been filled|expired|no longer available|no longer accepting applications)"
    r"|(?:this|the) (?:job(?: posting)?|position|role|opening) is no longer accepting applications"
    r"|(?:applications|the application period) (?:are|is|have) (?:closed|no longer accepted)"
    r"|no longer accepting applications)\b",
    re.I,
)
_RECEIPT = re.compile(
    r"(?:application (?:successfully )?(?:submitted|received)"
    r"|your application (?:has been|was) (?:successfully )?(?:submitted|received)"
    r"|(?:we (?:have )?(?:received|submitted) your application)"
    r"|(?:thank you|thanks) for applying)(?: (?P<relation>to|for) (?P<target>[^!?]+?))?[.!]?",
    re.I,
)
_CONTRADICTION = re.compile(
    r"\b(?:preview|sample (?:receipt|confirmation)|example (?:of|receipt|confirmation)|could not|"
    r"unsuccessful|something went wrong|(?:server|validation) error|(?:error|failed) (?:while|to|submitting)|"
    r"please (?:finish|complete|correct|verify)|fix required fields|not (?:yet )?(?:submitted|received)|"
    r"to (?:submit|finish|complete) (?:your|the) application|(?:click|press|select) (?:the )?submit|"
    r"(?:application|submission) (?:is )?(?:incomplete|pending)|one (?:last|more) step|"
    r"(?:receipt|confirmation) (?:example|sample)|you (?:will|may) see|frequently asked questions)\b",
    re.I,
)
_PRIOR_APPLICATION = re.compile(
    r"^(?![^.?!]*\?)(?:(?:you(?: have|[’']ve)? )?(?:already|previously) "
    r"(?:applied|submitted (?:your |an )?application)"
    r"|(?:you )?applied (?:on|to this|for this)\b"
    r"|(?:your |an )?application (?:has |was |is )?already (?:been )?(?:submitted|received|on file))\b",
    re.I,
)
_PENDING_VERIFICATION = re.compile(
    r"\b(?:(?:must|need to|please) (?:first )?(?:verify|confirm) (?:your )?"
    r"(?:e-?mail|phone|mobile|identity)|(?:e-?mail|phone|identity|account) verification "
    r"(?:is )?(?:required|pending)|(?:verify|confirm) your e-?mail (?:address )?to "
    r"(?:complete|finish|submit))\b",
    re.I,
)
_PLATFORM = re.compile(r"(?:^|\.)(?:linkedin\.com|indeed\.com)$")
_PLATFORM_APPLY = re.compile(r"(?:easy|quick|indeed) apply", re.I)
_QUERY_IDS = {
    "currentjobid",
    "jobid",
    "jk",
    "vjk",
    "gh_jid",
    "job_id",
    "requisitionid",
    "jobkey",
    "jobpostingid",
    "jobpostingurn",
    "postingid",
    "openingid",
    "positionid",
    "jobreqid",
    "job",
}
_PATH_IDS = re.compile(r"/(?:view|jobs?|requisitions?)/(?:[^/?#]*-)?([0-9]{2,})(?:/|$)", re.I)
_APPLICATION_SUFFIX = re.compile(r"(?:/(?:apply|application|confirmation|thank-you|submitted))+$", re.I)


def _normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).lower().split())


def _safe_url(value: str, base: str = "") -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or any(c.isspace() or c == "\\" for c in value.strip())
    ):
        return ""
    try:
        url = urljoin(base, value.strip())
        parts = urlsplit(url)
        if parts.scheme in ("https", "http") and parts.hostname and parts.username is None:
            return url if parts.port != 0 else ""
    except ValueError:
        pass
    return ""


def _url_identity(value: str) -> tuple[str, str, frozenset[str]]:
    parts = urlsplit(value)
    query = parse_qs(parts.query)
    path = _APPLICATION_SUFFIX.sub("", parts.path.rstrip("/"))
    ids = {
        identity.rsplit(":", 1)[-1].casefold()
        for key, values in query.items()
        if key.casefold() in _QUERY_IDS
        for identity in values
    }
    if match := _PATH_IDS.search(path):
        ids.add(match[1].casefold())
    return parts.netloc.casefold(), path, frozenset(ids)


def _identity(job: dict, snapshot: dict, url: str) -> tuple[bool, str]:
    expected = [
        _url_identity(candidate)
        for key in ("url", "apply_url")
        if (candidate := _safe_url(job.get(key) or ""))
    ]
    expected_ids = {identifier for _, _, ids in expected for identifier in ids}
    if job.get("requisition"):
        expected_ids.add(str(job["requisition"]).casefold())
    displayed_ids = {identifier.rsplit(":", 1)[-1].casefold() for identifier in snapshot["postingIds"]}
    if len(displayed_ids) > 1 or (
        displayed_ids and expected_ids and displayed_ids.isdisjoint(expected_ids)
    ):
        return False, "different_posting"
    for candidate in filter(None, (url, _safe_url(snapshot["canonical"], url))):
        host, path, ids = _url_identity(candidate)
        platform = bool(_PLATFORM.search(urlsplit(candidate).hostname or ""))
        if not any(
            host == expected_host
            and ids <= known_ids
            and (path == expected_path or (platform and bool(ids & known_ids)))
            for expected_host, expected_path, known_ids in expected
        ):
            return False, "different_posting"
    if snapshot["conflictingTitle"]:
        return False, "different_posting"
    if snapshot["ambiguous"] or not (snapshot["titleMatch"] and snapshot["companyMatch"]):
        return False, "unverified"
    return True, ""


def _apply_link(value: str, url: str) -> str:
    link = _safe_url(value, url)
    parts = urlsplit(link)
    if parts.hostname in {"www.linkedin.com", "linkedin.com"} and parts.path in {
        "/safety/go",
        "/redir/redirect",
    }:
        targets = parse_qs(parts.query).get("url", [])
        return _safe_url(targets[0]) if len(targets) == 1 else ""
    return link


def _route(url: str, apply: list[dict], has_form: bool) -> tuple[str, str]:
    host = urlsplit(url).hostname or ""
    platform = bool(_PLATFORM.search(host))
    if has_form:
        return ("platform_only" if platform else "direct"), ""
    urls = {link for control in apply if (link := _apply_link(control["url"], url))}
    urls.discard(url)
    external = {
        link
        for link in urls
        if (
            urlsplit(link).hostname != host
            if not platform
            else not _PLATFORM.search(urlsplit(link).hostname or "")
        )
    }
    if len(external) == 1:
        return "external", next(iter(external))
    if len(external) > 1:
        return "unresolved", ""
    if any(control["platform"] or _PLATFORM_APPLY.fullmatch(control["label"]) for control in apply):
        return "platform_only", ""
    if len(urls) == 1:
        return "direct", next(iter(urls))
    return "unresolved", ""


def _question_key(question: dict) -> str:
    fields = [question["name"], question["kind"], question["prompt"], question["description"]]
    fields.extend(option["label"] for option in question["options"])
    return "\n".join(fields)


def _receipt_target_matches(match: re.Match, job: dict) -> bool:
    if not (target := match["target"]):
        return True
    company = _normalize(job["company"]).rstrip(".")
    title = _normalize(job["title"]).rstrip(".")
    named = _normalize(target).rstrip(".")
    if match["relation"].lower() == "to":
        return named == company
    named = re.sub(r"^(?:the|our) ", "", named)
    return named in {
        f"{title}{role}{employer}"
        for role in ("", " role", " position", " opening")
        for employer in ("", f" at {company}", f" with {company}")
    }


def receipt_text(message: str, job: dict) -> bool:
    match = _RECEIPT.fullmatch(message)
    return bool(match and not _CONTRADICTION.search(message) and _receipt_target_matches(match, job))


def observe(page: Page, job: dict) -> dict:
    """Read the selected opening and visible application controls without interacting."""
    if not all(
        isinstance(job.get(key), str) and job[key].strip() for key in ("company", "title", "url")
    ):
        raise ValueError("An opening needs a company, title and URL")
    if not _safe_url(job["url"]) or (job.get("apply_url") and not _safe_url(job["apply_url"])):
        raise ValueError("Invalid opening URL")
    snapshot = page.evaluate(_SNAPSHOT, {key: _normalize(job[key]) for key in ("company", "title")})
    page_url = _safe_url(page.url)
    verified, issue = _identity(job, snapshot, page_url)
    route, apply_url = _route(page_url or job["url"], snapshot["apply"], snapshot["active_form"])
    messages = snapshot["messages"]
    notices = messages + snapshot["notices"]
    verification = snapshot["verification"]
    if not verification and any(_PENDING_VERIFICATION.search(message) for message in notices):
        verification = {"kind": "verification", "input_visible": False}
    closed = any(_CLOSED.match(message) for message in messages)
    restricted = any(_ACCESS.match(message) for message in messages)
    contradiction = snapshot["invalid"] or any(_CONTRADICTION.search(message) for message in notices)
    receipt_matches = [match for message in messages if (match := _RECEIPT.fullmatch(message))]
    receipt_signals = sorted({_normalize(match[0]) for match in receipt_matches})
    matching_receipt = bool(receipt_matches) and all(
        _receipt_target_matches(match, job) for match in receipt_matches
    )
    prior = verified and (
        any(_PRIOR_APPLICATION.match(message) for message in notices)
        or (matching_receipt and snapshot["active_form"] and not contradiction)
    )
    blocked_form = (
        restricted
        or closed
        or verification
        or prior
        or snapshot["ambiguous_form"]
        or snapshot["review_terms"]
    )
    questions = snapshot["questions"] if verified and not blocked_form else []
    for question in questions:
        question["key"] = _question_key(question)
    submit = snapshot["submit"] if verified and not blocked_form else None
    if submit:
        submit["ready"] = (
            submit.pop("valid")
            and submit["enabled"]
            and not contradiction
            and all(
                not question["invalid"] and (not question["required"] or question["answered"])
                for question in questions
            )
        )
    receipt = bool(
        verified
        and matching_receipt
        and not (verification or restricted or closed or contradiction or prior)
        and not (snapshot["active_form"] or snapshot["visible_fields"])
    )
    if prior:
        status = "prior_application"
    elif verification:
        status = "verification"
    elif restricted:
        status = "access_restricted"
    elif closed and verified:
        status = "closed"
    elif not verified:
        status = issue
    elif receipt:
        status = "receipt"
    elif snapshot["ambiguous_form"]:
        status = "ambiguous_form"
    elif snapshot["review_terms"]:
        status = "review_terms"
    elif submit and submit["ready"]:
        status = "ready"
    elif snapshot["active_form"]:
        status = "form"
    else:
        status = "posting"
    return {
        "status": status,
        "verified": verified,
        "url": page_url,
        "company": job["company"],
        "title": job["title"],
        "job_url": job["url"],
        "description": snapshot["description"] if verified else "",
        "route": route if verified else "unresolved",
        "apply_url": apply_url if verified else "",
        "questions": questions,
        "submit": submit,
        "verification": verification,
        "receipt": receipt,
        "receipt_signals": receipt_signals,
    }


def wait_for_verification(page: Page, timeout_ms: int) -> dict | None:
    """Wait for a visible code input or a challenge that needs a human."""
    if type(timeout_ms) is not int or timeout_ms <= 0:
        raise ValueError("Verification timeout must be a positive integer")
    try:
        result = page.wait_for_function(
            f"""() => {{
                const state = ({_VERIFICATION})(document.body);
                return state && (state.input_visible || state.kind === 'captcha') && state;
            }}""",
            timeout=timeout_ms,
        )
    except TimeoutError:
        return None
    try:
        return result.json_value()
    finally:
        result.dispose()


def fresh_receipt(before: dict, after: dict, *, response_status: int | None = None) -> bool:
    """Require a fresh receipt and a successful response from the same application dispatch."""
    return bool(
        before.get("verified")
        and before.get("submit")
        and before["submit"].get("ready")
        and after.get("verified")
        and after.get("receipt")
        and response_status is not None
        and 200 <= response_status < 400
        and all(before.get(key) == after.get(key) for key in ("company", "title", "job_url"))
        and bool(after.get("receipt_signals"))
        and not before.get("receipt_signals")
    )
