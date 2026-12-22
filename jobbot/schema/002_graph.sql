CREATE TABLE runs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    trigger_key TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    control TEXT NOT NULL DEFAULT 'active' CHECK(control IN ('active','paused','cancelled','complete')),
    budget INTEGER NOT NULL CHECK(budget > 0),
    used INTEGER NOT NULL DEFAULT 0 CHECK(used BETWEEN 0 AND budget),
    params TEXT NOT NULL,
    result TEXT NOT NULL DEFAULT '{}',
    created INTEGER NOT NULL,
    finished INTEGER,
    UNIQUE(kind,trigger_key)
);
CREATE INDEX runs_kind ON runs(kind,created DESC);
CREATE TABLE nodes (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id),
    step TEXT NOT NULL,
    subject TEXT NOT NULL,
    route TEXT NOT NULL CHECK(route IN ('local','dot','model')),
    state TEXT NOT NULL CHECK(state IN (
        'ready','running','retry','waiting_dot','waiting_person','waiting_model',
        'waiting_service','waiting_receipt','blocked','failed','done','cancelled')),
    resource TEXT,
    due INTEGER NOT NULL,
    max_failures INTEGER NOT NULL CHECK(max_failures>0),
    failures INTEGER NOT NULL DEFAULT 0,
    owner TEXT,
    token TEXT,
    expires INTEGER,
    payload TEXT NOT NULL,
    checkpoint TEXT NOT NULL DEFAULT '{}',
    reason TEXT NOT NULL DEFAULT '',
    updated INTEGER NOT NULL,
    UNIQUE(run_id,step,subject),
    CHECK((state='running')=(owner IS NOT NULL AND token IS NOT NULL AND expires IS NOT NULL))
);
CREATE UNIQUE INDEX resource_owner ON nodes(resource) WHERE state='running';
CREATE INDEX node_queue ON nodes(route,state,due);
CREATE INDEX node_lookup ON nodes(subject,step);
CREATE TABLE edges (
    node_id TEXT NOT NULL REFERENCES nodes(id),
    needs TEXT NOT NULL REFERENCES nodes(id),
    PRIMARY KEY(node_id,needs),
    CHECK(node_id<>needs)
);
CREATE TABLE transitions (
    id INTEGER PRIMARY KEY,
    node_id TEXT NOT NULL REFERENCES nodes(id),
    at INTEGER NOT NULL,
    state TEXT NOT NULL,
    reason TEXT NOT NULL,
    checkpoint TEXT NOT NULL
);
CREATE INDEX node_history ON transitions(node_id,id);
