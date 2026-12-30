ALTER TABLE requirement_evidence ADD COLUMN clarification INTEGER NOT NULL DEFAULT 0 CHECK(clarification IN (0,1));
