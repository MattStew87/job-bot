# Guided Job Bot

Start the Windows worker and open **Overview**. Ask [Dot](dot.md) to start or resume the day. A recap alone reads saved totals. Repeating the same daily request reuses the search and its history.

1. Job Bot fetches postings, removes duplicates and applies explicit restrictions. Signed-in Codex assesses duties, experience and gaps, cites evidence and selects an approved AI or general résumé. A data job at an AI firm still uses the general résumé. The worker checks the fit floor. Missing mandatory evidence stays in review.
2. Dot can research promising employers concurrently. It records sources, drafts each message and recommends referral delays. A delay requires fit of at least 80 and a credible referral. Existing holds require owner release. Drafts stay unsent.
3. Review the shortlist once. Selecting an opening saves its exact revision. A changed job, withdrawn PDF, revoked approval, untrusted destination or missing permission blocks the browser. Job Bot handles supported forms and written answers. Dot gets technical exceptions only after the browser closes. The owner handles missing facts, sensitive commitments and sign-in.
4. Gmail checks and labeling run independently. A pending attempt cannot repeat. Only verified evidence can confirm an application. History shows Applied, Interview and Rejected. Skipped openings remain in the private store.

## Windows enrollment

Use the pinned Python SDK installed by the project. Run `.\.venv\Scripts\python.exe -m jobbot.signed_codex` from the checkout for a synthetic sign-in check. It uses the current ChatGPT account. API keys, shell, web search and connected tools are disabled for decisions. The worker sends selected facts and job text to Codex. Routine mail and local lookups consume no model calls.

With applications, outreach and paid models off, the local owner command `configure_guided` takes two approved document IDs (`ai_resume`, `general_resume`) and reviewed lists of schools, companies, referrals and local exceptions. Office exceptions must be saved locations. Keep these values private. Re-enroll when replacing a track. See [migration](migration.md).

At 20% remaining in either usage window the run pauses. The owner can override that buffer for the displayed run only. A hard limit, missing login or unknown allowance still blocks decisions. Cached batches survive retries. Use [activation](activation.md) separately for applications and each communication channel. After a supervised trial, the optional local command `python -m jobbot authorize automatic` requires a new confirmation to skip individual job approval. Disable with `python -m jobbot disable automatic`. Explicit revocations still block work. A restore clears automatic mode.

## Rehearsal

Run `python -m pytest -q tests/test_guided_day.py tests/test_guided_forms.py tests/test_guided_ranking.py tests/test_shortlist.py tests/test_signed_codex.py` in the project environment. Temporary stores, synthetic decisions and intercepted form submissions exercise both PDF tracks, interruption, delayed proof and repeat requests. A successful rehearsal grants no permissions.
