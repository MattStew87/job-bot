ALTER TABLE mail_messages ADD COLUMN receipt_job_id TEXT REFERENCES jobs(id);
ALTER TABLE mail_messages ADD COLUMN matched_job_id TEXT REFERENCES jobs(id);
