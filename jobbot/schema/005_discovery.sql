CREATE TABLE sources (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    locator TEXT NOT NULL,
    selector TEXT NOT NULL DEFAULT '',
    origin TEXT NOT NULL,
    enabled INTEGER NOT NULL,
    trusted INTEGER NOT NULL,
    last_started INTEGER,
    last_success INTEGER,
    received INTEGER,
    failure TEXT,
    UNIQUE(kind,locator)
);
CREATE INDEX source_rotation ON sources(enabled,last_started);
CREATE TABLE search_batches (
    node_id TEXT PRIMARY KEY REFERENCES nodes(id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    postings TEXT NOT NULL,
    received INTEGER NOT NULL
);
CREATE INDEX batches ON search_batches(run_id);
CREATE TABLE search_hits (
    run_id TEXT NOT NULL REFERENCES runs(id),
    job_id TEXT NOT NULL REFERENCES jobs(id),
    route TEXT NOT NULL,
    score INTEGER NOT NULL,
    decision TEXT NOT NULL,
    grade TEXT NOT NULL,
    source TEXT NOT NULL,
    at INTEGER NOT NULL,
    PRIMARY KEY(run_id,job_id)
);
CREATE INDEX search_rank ON search_hits(run_id,score DESC);
CREATE INDEX grade_history ON search_hits(job_id,at);
