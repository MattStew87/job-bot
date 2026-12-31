ALTER TABLE applications ADD COLUMN origin_job_id TEXT REFERENCES applications(job_id)
    CHECK (origin_job_id <> job_id);
CREATE UNIQUE INDEX interview_origin ON applications(origin_job_id) WHERE origin_job_id IS NOT NULL;
