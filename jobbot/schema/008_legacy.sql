CREATE TABLE legacy_imports (
    id TEXT PRIMARY KEY,
    source_digest TEXT NOT NULL,
    at INTEGER NOT NULL,
    backup TEXT NOT NULL,
    counts TEXT NOT NULL
);
CREATE TABLE legacy_records (
    category TEXT NOT NULL,
    legacy_id TEXT NOT NULL,
    digest TEXT NOT NULL,
    import_id TEXT NOT NULL REFERENCES legacy_imports(id),
    entity_id TEXT,
    state TEXT NOT NULL CHECK(state IN ('history','review','accepted')),
    record TEXT NOT NULL,
    PRIMARY KEY(category,legacy_id)
);
CREATE INDEX legacy_status ON legacy_records(category,state);
CREATE INDEX legacy_entity ON legacy_records(entity_id,category);
