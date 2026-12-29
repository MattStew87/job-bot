# Readiness and verification

Use [activation](activation.md) for a private first run and [evaluation](evaluation.md) for the measured results. Run `.\jobbot.ps1 Verify` to check the Windows checkout. Tests create disposable databases, fake accounts and isolated browser pages. The suite needs no production credentials.

## What runs where

| Place | Verified behavior | What still needs the owner |
| --- | --- | --- |
| Windows | Installer, hidden worker, loopback dashboard, CLI, Chrome fixtures, DPAPI round trip, backup, restore and restart. [Startup export](windows.md#optional-start-at-sign-in) creates a task definition. | Optional sign-in registration and a check after a real reboot. Keep the computer awake for scheduled work. |
| [Connected task](dot.md) | Codex discovered the local skill. Separate Windows processes read short tool schemas, shared a daily run and saved a research result without duplicating the draft. | Enable the computer connection in Dot and check a read-only recap. A real Dot browser, signed-in sites and cross-device handoff require that connection. |
| [Job search](../workflows/discovery/README.md) | Public listings were read from selected boards, a feed, Who Is Hiring and SAIC. Ranking and recovery use isolated replay. SAIC always remains manual. | Select roles and sources. Sign in to supplemental platforms where required. The entire catalog has no live availability guarantee. |
| [Applications](../workflows/applications/README.md) | Simple native HTML forms use a restricted local Chrome session. Complex controls, scripts and new conditions go to interactive review. A local fixture verified a single POST and PDF. | Enter private facts, approve the résumé, verify hosts and review the queue before activation. No real employer submission was used for testing. |
| [Gmail](../workflows/inbox/README.md) | Mock authorization, incremental sync, catch-up, mixed threads, receipts, interviews, rejection and manual correction. | Grant read access and verify one real mailbox. Optional [Gmail labels](../workflows/inbox/README.md#optional-gmail-labels) and sending each require separate authorization. |
| [Networking](../workflows/networking/README.md) | Bounded search, contact evidence, job holds, draft approval, simulated provider acknowledgements and replies. | Confirm browser access and recipient routes. Each contact and follow-up requires exact review before delivery. |
| [Advisory models](models.md) | Local evidence selection, handoffs, structured fake replies, pricing and retry limits. | Choose whether to use an API. No live provider, model quality or actual charge was tested. |
| [Career Desk](legacy-export.md) | Synthetic snapshot export, import preview, transaction rollback, review and repeat import. | Choose the private backup, check the preview and authorize any real import. |
| [Cloud and GitHub](cloud.md) | Published private environment with one repository, package-manager access and no VPN. A fresh task fetched main and ran the Linux suite. Windows SSH published source changes and GitHub Actions checked both platforms. | Restricted cloud push probes returned HTTP 403. Keep credentials on Windows. Use the documented patch workflow if needed. |

## Critical scenarios

These checks correspond to the numbered cases in [the implementation plan](../IMPLEMENTATION_PLAN.md). For a focused run use `.\.venv\Scripts\python.exe -m pytest -q` followed by the relevant paths. Build the dashboard before browser tests.

| Case | Evidence |
| --- | --- |
| 1. Daily search | [A complete synthetic day](../tests/test_day.py) and [feed orchestration](../tests/test_discovery.py) |
| 2. Duplicate postings | [Aliases, reposts and earlier history](../tests/test_daily_edges.py) |
| 3. Unknown qualification | [Scoped evidence and withdrawal](../tests/test_posting_review.py) |
| 4. Preferred experience | [Required and optional criteria](../tests/test_qualification.py) and [frozen cases](../tests/test_benchmark.py) |
| 5. Networking hold | [Separate search and release](../tests/test_network_workflow.py) |
| 6. Group questions and resume | [Application decisions](../tests/test_applications.py), [profile changes](../tests/test_profile_questions.py) and [phone interactions](../tests/test_dashboard.py) |
| 7. Technical recovery | [Browser recovery and verification handoff](../tests/test_interactive_handoff.py) |
| 8. Interrupted submission | [Real Chrome with an isolated endpoint](../tests/test_browser_flow.py) and [revalidation](../tests/test_revalidation.py) |
| 9. Late confirmation | [Delayed proof after an outage](../tests/test_day.py) |
| 10. False email match | [Retraction and preserved uncertainty](../tests/test_correspondence.py) |
| 11. Invitation for another role | [Different requisitions and mixed threads](../tests/test_mail_decisions.py) |
| 12. Edit an approved draft | [Exact content checks](../tests/test_outreach.py) |
| 13. Duplicate outreach | [Dispatch and reconciliation](../tests/test_delivery.py) |
| 14. Restart during work | [Process restart](../tests/test_restart.py) and [forced worker exit](../tests/test_service.py) |
| 15. Dot unavailable | [Independent local work](../tests/test_worker.py) |
| 16. Gmail authorization lost | [Cursor recovery](../tests/test_inbox.py) |
| 17. Stale ownership | [Expired tokens and browser locks](../tests/test_graph.py) |
| 18. Concurrent claims | [Atomic workflow ownership](../tests/test_graph.py) and [application exclusivity](../tests/test_applications.py) |
| 19. Changing pagination | [Discard and retry an inconsistent listing](../tests/test_saic.py) |
| 20. Pause and restart | [Worker pause](../tests/test_worker.py) and [paused workflow after upgrade and restore](../tests/test_profile_questions.py) |

The [privacy scanner](../tools/privacy.py) and its [tests](../tests/test_privacy.py) supplement manual review. They cannot recognize every personal detail. Keep screenshots, provider exports, application fixtures from real sites and local operating records out of Git.
