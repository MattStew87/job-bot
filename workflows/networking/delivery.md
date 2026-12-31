# Deliver a reviewed message

Use this playbook only after the owner has authorized the channel and approved the individual message. During development skip all live sends. A request to research, draft, edit, connect an account or start a session gives no permission to send.

```mermaid
flowchart LR
    A[Owner selects exact drafts] --> B{Channel enabled?}
    B -- No --> C[Leave unsent]
    B -- Yes --> D[Reserve and compare payload]
    D --> E[Consume once]
    E --> F{Proof from provider?}
    F -- Yes --> G[Record reference and watch replies]
    F -- No --> H[Hold for reconciliation]
```

1. Check `system_status` for availability, pause and channel permissions. In Networking, the owner can select all current drafts across pages or use individual checkboxes. Selection only stages exact revisions for review. Require the owner to read the full text, recipient, action, channel and attachments in the confirmation and explicitly approve the batch. A change requires new approval.
2. The local worker handles Gmail. Never duplicate it in a browser. On provider rejection the message returns for review. If authorization is missing leave the queue alone and report the connection issue.
3. For LinkedIn, use `get_approved_outreach`. Check the exact profile, free route and intended action on the supported site. Stop on a different account, missing note field, paid prompt, existing invitation, previous send or changed recipient. Never send a blank invitation.
4. Immediately before acting, use `begin_outreach` with the selected draft ID, visible canonical profile URL and action. Use the returned text unchanged for that one action. Verify the displayed text and recipient again. If the content is truncated, the reservation expires or a challenge intervenes, stop. Never retry a click or reuse a payload.
5. Only after positive provider confirmation call `record_outreach_result` with the attempt ID, token and unique message or invitation reference. Report the saved state. No reference means uncertain. Ask the owner to check Sent or Invitations and reconcile with positive evidence after the dispatcher stops. Silence, a timeout or an empty search cannot prove nondelivery.
6. Read replies in Networking. Follow the [follow-up writing steps](README.md#write-a-follow-up) for an existing conversation. Each follow-up requires a new review. Report drafts, approvals, confirmed sends, unanswered attempts and replies separately. Keep application holds intact.
