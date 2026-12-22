PRAGMA application_id=1246708290;
CREATE TABLE settings (
    name TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE events (
    id INTEGER PRIMARY KEY,
    at INTEGER NOT NULL,
    kind TEXT NOT NULL,
    subject TEXT NOT NULL,
    details TEXT NOT NULL
);
CREATE INDEX events_subject ON events(subject, id DESC);
CREATE INDEX events_day ON events(at, kind);
CREATE TABLE logins (
    digest TEXT PRIMARY KEY,
    purpose TEXT NOT NULL CHECK(purpose IN ('launch','session')),
    expires INTEGER NOT NULL
);
CREATE TABLE documents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    content BLOB NOT NULL,
    digest TEXT NOT NULL UNIQUE,
    approved INTEGER NOT NULL DEFAULT 0,
    created INTEGER NOT NULL
);
