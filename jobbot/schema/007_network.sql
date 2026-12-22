CREATE TABLE networking_searches (
    id TEXT PRIMARY KEY,
    job_id TEXT,
    trigger TEXT NOT NULL UNIQUE,
    criteria TEXT NOT NULL,
    target INTEGER NOT NULL CHECK(target > 0),
    search_limit INTEGER NOT NULL CHECK(search_limit > 0),
    candidate_limit INTEGER NOT NULL CHECK(candidate_limit > 0),
    created INTEGER NOT NULL,
    deadline INTEGER NOT NULL
);
CREATE TABLE networking_queries (
    id TEXT PRIMARY KEY,
    search_id TEXT NOT NULL REFERENCES networking_searches(id),
    position INTEGER NOT NULL,
    lane TEXT NOT NULL,
    terms TEXT NOT NULL,
    result TEXT,
    completed INTEGER,
    UNIQUE(search_id, position)
);
CREATE TABLE networking_contacts (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created INTEGER NOT NULL
);
CREATE TABLE networking_identities (
    identity TEXT PRIMARY KEY,
    contact_id TEXT NOT NULL REFERENCES networking_contacts(id)
);
CREATE TABLE networking_candidates (
    id TEXT PRIMARY KEY,
    query_id TEXT NOT NULL REFERENCES networking_queries(id),
    contact_id TEXT REFERENCES networking_contacts(id),
    position INTEGER NOT NULL,
    name TEXT NOT NULL,
    company TEXT NOT NULL,
    status TEXT NOT NULL,
    relationship TEXT NOT NULL,
    score INTEGER NOT NULL,
    evidence TEXT NOT NULL,
    routes TEXT NOT NULL,
    UNIQUE(query_id, position)
);
CREATE INDEX networking_candidate_contact ON networking_candidates(contact_id);
CREATE TABLE networking_conversations (
    id TEXT PRIMARY KEY,
    contact_id TEXT NOT NULL UNIQUE REFERENCES networking_contacts(id),
    job_id TEXT,
    created INTEGER NOT NULL
);
CREATE TABLE outreach_drafts (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES networking_conversations(id),
    candidate_id TEXT NOT NULL REFERENCES networking_candidates(id),
    action TEXT NOT NULL CHECK(action IN ('initial', 'connection_request', 'followup')),
    channel TEXT NOT NULL CHECK(channel IN ('email', 'linkedin_message', 'linkedin_connection')),
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    document_ids TEXT NOT NULL,
    reply_to TEXT,
    thread_id TEXT,
    state TEXT NOT NULL CHECK(state IN ('review', 'approved', 'declined', 'sent')),
    approval TEXT,
    approved_at INTEGER,
    revision INTEGER NOT NULL DEFAULT 1,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL
);
CREATE INDEX outreach_drafts_conversation ON outreach_drafts(conversation_id);
CREATE TABLE outreach_attempts (
    id TEXT PRIMARY KEY,
    draft_id TEXT NOT NULL REFERENCES outreach_drafts(id),
    conversation_id TEXT NOT NULL REFERENCES networking_conversations(id),
    channel TEXT NOT NULL,
    payload_digest TEXT NOT NULL,
    token TEXT NOT NULL UNIQUE,
    state TEXT NOT NULL CHECK(state IN ('reserved', 'uncertain', 'sent', 'failed', 'expired')),
    created INTEGER NOT NULL,
    expires INTEGER NOT NULL,
    dispatched INTEGER,
    resolved INTEGER,
    message_id TEXT,
    internet_message_id TEXT,
    thread_id TEXT,
    delivery_evidence TEXT
);
CREATE UNIQUE INDEX outreach_one_active_attempt ON outreach_attempts(conversation_id)
    WHERE state IN ('reserved', 'uncertain');
CREATE UNIQUE INDEX outreach_unique_delivery ON outreach_attempts(channel, message_id)
    WHERE message_id IS NOT NULL;
CREATE INDEX outreach_thread_lookup ON outreach_attempts(channel, thread_id, state);
CREATE TABLE networking_replies (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES networking_conversations(id),
    attempt_id TEXT NOT NULL REFERENCES outreach_attempts(id),
    received INTEGER NOT NULL,
    sender TEXT NOT NULL,
    thread_id TEXT,
    subject TEXT NOT NULL
);
CREATE INDEX networking_reply_conversation ON networking_replies(conversation_id, received);
