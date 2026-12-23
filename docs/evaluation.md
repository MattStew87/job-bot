# Verification and evaluation

Build the dashboard first. Use the virtual environment from the [installation instructions](../README.md). Every test creates its own private store. Never point tests at an existing job history or account.

```powershell
npm.cmd run build
.\.venv\Scripts\python.exe -m pytest -q -W error
.\.venv\Scripts\python.exe -m tools.evaluate --gate
.\.venv\Scripts\python.exe -m tools.evaluate --cases evals/independent.json --gate
.\.venv\Scripts\python.exe -m tools.evaluate --cases evals/holdout.json --gate --details
.\.venv\Scripts\python.exe -m tools.evaluate --cases evals/field.json --gate --details
.\.venv\Scripts\python.exe -m tools.evaluate --cases evals/release.json --gate --details
.\.venv\Scripts\python.exe -m tools.evaluate_mail --gate
```

## Qualification

Each independent writer used fictional facts and wrote labels before running the grader. The controller passes only the posting, profile and preferences. The eligibility gate requires at least 95% precision, at least 95% recall and at most 5,000 grading tokens per case for **each** file. The deterministic grader makes zero provider calls. Separately requested explanations and drafts are metered in the private ledger. A label of clarify or insufficient keeps the opening for review.

| Synthetic cohort | First precision | First recall | First exact matches | Replay after fixes |
| --- | ---: | ---: | ---: | ---: |
| qualification | 84.38% | 87.10% | 67/80 | 80/80 |
| independent | 83.33% | 89.29% | 70/84 | 83/84 |
| holdout | 84.91% | 86.54% | 101/120 | 118/120 |
| field | 79.07% | 62.96% | 83/120 | 118/120 |
| release | 75.00% | 96.00% | 102/120 | 119/120 |

The holdout cohort was frozen before scoring at commit `382147a`. Its first run wrongly approved eight cases and missed seven eligible jobs. Scoped residence, language, shift requirements, degree alternatives and professional experience drove the changes. Two conflicting postings in this cohort get clarify instead of insufficient. Both still require review. In the independent cohort, the grader approves 27 of 28 eligible openings. It holds one because the profile establishes Python experience without saying whether it was in production.

The field cohort was frozen at SHA-256 `e6242cdcffa15d8ce31111c984dcf270fe21e0979b16274004f336f0d52305b3` and first run with the grader in `b7f2996`. Longer postings exposed title-only filtering, mixed priorities in a sentence and incomplete tool and employment context. The first run missed 20 of 54 eligible openings, wrongly approved nine and hard-rejected 15 that deserved retention. The revised rules reach 52/54 recall and 52/52 precision on replay. One API ownership record does not establish two years of REST work. Paid SQL work does not establish production SQL tenure. Both postings remain in review.

The release cohort was frozen at SHA-256 `8df905496db16e3280ac035a4462a001ad94f3d1d5d2e570a73bcc06fec43d30` before scoring with `2b17006`. Of 64 initial approvals, 15 needed clarification or employer evidence and one was unsuitable. Changes addressed prior duties, specialized tenure, credentials, travel, missing employment terms and citizenship alternatives. On replay, the grader correctly approved 49 of 50 eligible jobs with no false approvals. A deployment lacks explicit production context, so that case stays in review.

Across the five unchanged files, 518 of 524 decisions match exactly. All 211 approvals are supported by the labels. Four other eligible jobs go to review (211/215 recall, 98.14%). All potentially relevant jobs were retained and no grading tokens were used. The [regression test](../tests/test_benchmark.py) also pins file hashes and checks for false approvals and hard rejections.

All five sets now serve as regression tests. They do not estimate live accuracy. The command reports unknowns held, hard exclusions, review retention, false rejections, missed eligible roles, a confusion matrix and a dataset hash. Exact labels are judgment calls, the geography rules do not calculate travel distances and unfamiliar language can still hide a requirement. Preserve initial predictions when adding a fresh set. Freeze it before inspection. Never edit labels to pass the gate.

## Mail matching and proof

The [mail corpus](../evals/correspondence.json) was written and frozen before its author inspected the matcher. Fifteen scenarios exercise 20 automatic decisions and one owner correction in separate temporary databases. The [runner](../tools/evaluate_mail.py) passes each synthetic message through inbox sync and compares the resulting link, active proofs and confirmation state with the labels. It never requests mail access.

| Result | First run at `2b17006` | Replay after fixes |
| --- | ---: | ---: |
| Correct links plus correct abstentions | 7/20 | 20/20 |
| Linked automatically | 1/20 | 14/20 |
| Incorrect automatic links | 0 | 0 |
| Missed links | 13 | 0 |
| Incorrect proof observations | 1 | 0 |
| Missing proof observations | 7 | 0 |

The initial errors included a receipt reassigned to the wrong requisition, roles within a mixed thread and historical messages that belonged to a posting but preceded its current attempt. Six messages should remain unlinked. Counts of proof errors include each observation of each job after each step. This is a small regression set of normalized messages. Provider authentication, MIME parsing, real matching accuracy and email delivery require separate evidence.

## Other evidence

- [Discovery](../tests/test_discovery.py) covers rotation limits, joining complete sources, duplicates, review holds, supplementation and the previous good employer list. [Reader fixtures](../tests/test_readers.py) and [SAIC tests](../tests/test_saic.py) exercise malformed data and count drift.
- Live public GET checks on December 22, 2026 returned 34 Ashby, 211 Greenhouse, 10 Lever and 13 Remotive jobs from one registration each. The Who Is Hiring reader recovered 27 direct postings after a stale-link fix. One full SAIC scan read 986 unique openings in 62 seconds across 30 requests. All were marked manual. These samples cannot establish availability across the catalog or private registrations.
- [Application checks](../tests/test_applications.py), [form fixtures](../tests/test_forms.py) and the [Chrome flow](../tests/test_browser_flow.py) exercise concurrent claims, question grouping, evidence revisions, expiry, verification, submission and recovery. A loopback endpoint receives the exact generated PDF and returns a redirect. It must see just one POST.
- [Worker](../tests/test_worker.py) and [graph](../tests/test_graph.py) checks exercise restarts and stale owners. [Provider tests](../tests/test_models.py) use offline responses for accounting, failures, retries, cancellation, cache and budget limits.
- [Gmail fixtures](../tests/test_gmail.py), [message rules](../tests/test_mail_rules.py) and [reconciliation](../tests/test_inbox.py) check OAuth failures, cursor replay, verified senders, unrelated roles, late receipts, corrections and ephemeral verification. No real mailbox or delivery is required.

## Isolated daily run

Run `python -m pytest -q tests/test_day.py tests/test_journey.py` in the project environment. The [coordinated day](../tests/test_day.py) uses a controlled clock, temporary SQLite database, injected feeds, simulated browser reports and in-memory Gmail transport. The scheduler and a task race to start the same work. The test closes and reopens the store, then retries after an authentication failure. See [browser verification](../tests/test_browser_flow.py) for the separate real Chromium exercise.

Five different openings reached evaluation, including one unresolved qualification and four qualifying results. One networking hold stayed in place. Two application fields were answered together. Of two eligible dispatches, one recovered from a technical problem and received a late confirmation after 1,930 simulated seconds. An owner-corrected false receipt left the other attempt uncertain. The run recorded zero repeat dispatches, one owner answer affecting the completed application and one repeated question among two. The two researched contacts yielded one reachable person, one edited and reapproved draft, one fake provider acknowledgement and one reply. No employer, contact, account or paid provider participated.

The [queue cases](../tests/test_journey.py) cover offers of work behind disabled destinations and employer limits, corrections during an application, and supplemental results arriving before an employer source. The [metric definitions](metrics.md) explain which counts the ledger can establish.
