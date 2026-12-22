CREATE TABLE model_attempts (
    id INTEGER PRIMARY KEY,
    batch_id TEXT NOT NULL,
    request_key TEXT NOT NULL,
    attempt INTEGER NOT NULL,
    started INTEGER NOT NULL,
    ended INTEGER,
    provider TEXT NOT NULL,
    purpose TEXT NOT NULL,
    model TEXT NOT NULL,
    actual_model TEXT,
    service_tier TEXT,
    provider_request TEXT,
    outcome TEXT NOT NULL,
    discard_reason TEXT,
    input_tokens INTEGER,
    cached_input_tokens INTEGER,
    cache_write_tokens INTEGER,
    output_tokens INTEGER,
    reserved_microusd INTEGER NOT NULL,
    estimated_microusd INTEGER,
    pricing TEXT,
    UNIQUE(batch_id, attempt)
);
CREATE INDEX model_attempts_budget ON model_attempts(provider, purpose, started);
CREATE INDEX model_attempts_pending ON model_attempts(request_key, started) WHERE ended IS NULL;
CREATE TABLE model_cache (
    request_key TEXT PRIMARY KEY,
    expires INTEGER NOT NULL,
    result TEXT NOT NULL
);
