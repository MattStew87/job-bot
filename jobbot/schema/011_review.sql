CREATE TABLE requirement_evidence (
    id INTEGER PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id),
    scope TEXT NOT NULL,
    question TEXT NOT NULL,
    note TEXT NOT NULL,
    created INTEGER NOT NULL,
    retired INTEGER
);
CREATE UNIQUE INDEX current_evidence ON requirement_evidence(job_id,scope,question) WHERE retired IS NULL;

ALTER TABLE applications ADD COLUMN review_required INTEGER NOT NULL DEFAULT 0 CHECK(review_required IN (0,1));
ALTER TABLE jobs ADD COLUMN grade_key TEXT;
CREATE TABLE posting_changes (
    id INTEGER PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id),
    fields TEXT NOT NULL,
    previous TEXT NOT NULL,
    revision TEXT NOT NULL,
    created INTEGER NOT NULL
);
CREATE INDEX posting_change_history ON posting_changes(job_id,id DESC);
