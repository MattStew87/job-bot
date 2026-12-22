CREATE TABLE companies (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL
);
CREATE TABLE jobs (
    id TEXT PRIMARY KEY,
    employer TEXT NOT NULL REFERENCES companies(id),
    title TEXT NOT NULL,
    data TEXT NOT NULL,
    manual INTEGER NOT NULL,
    decision TEXT NOT NULL CHECK(decision IN ('eligible','unsuitable','clarify','insufficient')),
    score INTEGER NOT NULL CHECK(score BETWEEN 0 AND 100),
    grade TEXT NOT NULL,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL
);
CREATE INDEX job_search ON jobs(employer,title);
CREATE INDEX job_grade ON jobs(decision,score DESC);
CREATE TABLE identities (
    alias TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id)
);
CREATE INDEX job_aliases ON identities(job_id);
CREATE TABLE sightings (
    job_id TEXT NOT NULL REFERENCES jobs(id),
    source TEXT NOT NULL,
    url TEXT NOT NULL,
    first_seen INTEGER NOT NULL,
    last_seen INTEGER NOT NULL,
    PRIMARY KEY(job_id,source,url)
);
CREATE TABLE applications (
    job_id TEXT PRIMARY KEY REFERENCES jobs(id),
    node_id TEXT REFERENCES nodes(id),
    stage TEXT NOT NULL CHECK(stage IN ('review','ready','needs_answer','verification','held','in_progress',
        'recovery','awaiting_confirmation','applied','interview','offer','rejected','closed','skipped')),
    strategy TEXT NOT NULL,
    hold TEXT,
    released INTEGER,
    stopped INTEGER NOT NULL DEFAULT 0,
    blocker TEXT,
    failures INTEGER NOT NULL DEFAULT 0,
    resume_id TEXT REFERENCES documents(id),
    attempted_at INTEGER,
    applied_at INTEGER,
    interview_stage TEXT CHECK(interview_stage IN ('needs_scheduling','scheduled','awaiting_outcome')),
    interview_at TEXT,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL
);
CREATE INDEX application_history ON applications(stage,updated DESC);
CREATE TABLE attempts (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES applications(job_id),
    node_id TEXT REFERENCES nodes(id),
    state TEXT NOT NULL CHECK(state IN ('reserved','uncertain','confirmed','disproved')),
    stamp TEXT NOT NULL,
    created INTEGER NOT NULL,
    dispatched INTEGER,
    resolved INTEGER
);
CREATE UNIQUE INDEX single_attempt ON attempts(job_id) WHERE state<>'disproved';
CREATE TABLE proofs (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES applications(job_id),
    attempt_id TEXT REFERENCES attempts(id),
    kind TEXT NOT NULL,
    ref TEXT NOT NULL,
    detail TEXT NOT NULL,
    at INTEGER NOT NULL,
    UNIQUE(kind,ref)
);
CREATE TABLE knowledge (
    id TEXT PRIMARY KEY,
    topic TEXT NOT NULL,
    scope TEXT NOT NULL,
    revision INTEGER NOT NULL,
    prompt TEXT NOT NULL,
    answer TEXT NOT NULL,
    origin TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created INTEGER NOT NULL,
    UNIQUE(topic,scope,revision)
);
CREATE UNIQUE INDEX current_fact ON knowledge(topic,scope) WHERE active=1;
CREATE TABLE questions (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES applications(job_id),
    topic TEXT NOT NULL,
    scope TEXT NOT NULL,
    prompt TEXT NOT NULL,
    details TEXT NOT NULL,
    suggestion TEXT,
    evidence TEXT,
    answer_id TEXT REFERENCES knowledge(id),
    created INTEGER NOT NULL,
    UNIQUE(job_id,topic,scope)
);
CREATE INDEX unresolved ON questions(answer_id,topic,scope);
CREATE TABLE responses (
    job_id TEXT NOT NULL REFERENCES applications(job_id),
    field TEXT NOT NULL,
    prompt TEXT NOT NULL,
    answer TEXT NOT NULL,
    evidence TEXT NOT NULL,
    at INTEGER NOT NULL,
    PRIMARY KEY(job_id,field)
);
CREATE TABLE submission_answers (
    attempt_id TEXT PRIMARY KEY REFERENCES attempts(id),
    resume_id TEXT NOT NULL REFERENCES documents(id),
    answers TEXT NOT NULL
);
