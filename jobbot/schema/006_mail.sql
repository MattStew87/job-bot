CREATE TABLE mail_threads (
    id TEXT PRIMARY KEY,
    first_seen INTEGER NOT NULL,
    latest INTEGER NOT NULL
);
CREATE TABLE mail_messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES mail_threads(id),
    sender TEXT NOT NULL,
    verified INTEGER NOT NULL,
    received_at INTEGER NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    internet_message_id TEXT,
    links TEXT NOT NULL,
    category TEXT NOT NULL,
    job_id TEXT REFERENCES jobs(id),
    conversation_id TEXT,
    review INTEGER NOT NULL,
    linked_by TEXT,
    node_id TEXT REFERENCES nodes(id)
);
CREATE INDEX mail_by_job ON mail_messages(job_id,received_at);
CREATE INDEX mail_by_thread ON mail_messages(thread_id,job_id);
CREATE INDEX inbox_review ON mail_messages(review,received_at DESC);
CREATE TABLE verification_mail (
    id TEXT PRIMARY KEY,
    sender TEXT NOT NULL,
    received_at INTEGER NOT NULL,
    consumed INTEGER
);
CREATE TABLE outcome_events (
    id INTEGER PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES applications(job_id),
    kind TEXT NOT NULL,
    interview_stage TEXT,
    interview_at TEXT,
    message_id TEXT REFERENCES mail_messages(id),
    active INTEGER NOT NULL DEFAULT 1,
    at INTEGER NOT NULL
);
CREATE INDEX outcome_timeline ON outcome_events(job_id,active,at);
CREATE UNIQUE INDEX message_outcome ON outcome_events(message_id) WHERE active=1;
CREATE TABLE mail_baselines (
    job_id TEXT PRIMARY KEY REFERENCES applications(job_id),
    stage TEXT NOT NULL,
    applied_at INTEGER,
    interview_stage TEXT,
    interview_at TEXT
);
