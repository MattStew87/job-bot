# Networking

**Start** — Dot receives a target count, contact criteria, and a search limit.

```mermaid
flowchart TD
  A[Search for people] --> B[Check fit and remove duplicates]
  B --> C{Verified contact route?}
  C -->|No| D[Record reason and continue search within limit]
  C -->|Yes| E[Draft from verified details]
  E --> F{You approve the recipient, channel and text?}
  F -->|Edit| E
  F -->|Decline| G[Close without sending]
  F -->|Approve| H[Check prior sends and claim draft]
  H --> I[Send once]
  I --> J{Delivery recorded?}
  J -->|Yes| K[Track replies]
  J -->|Unclear| L[Check sent history before retry]
```

**Approval** — Present drafts together. Store a separate approval for each recipient, channel, and exact message. Any change requires fresh approval.

**Recovery** — If the search falls short, report how many candidates lacked a contact route or supporting evidence. Never invent details to fill the quota.

**Done** — Record confirmed sends, declined drafts, and unresolved outcomes separately. Count a person as ready only when a usable draft and contact route exist.
