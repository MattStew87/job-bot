ALTER TABLE questions ADD COLUMN profile_evidence TEXT CHECK(profile_evidence IS NULL OR answer_id IS NULL);
CREATE VIEW pending_questions AS SELECT q.*,q.rowid AS position
    FROM questions q WHERE answer_id IS NULL AND profile_evidence IS NULL;
