CREATE TABLE pending_labels (
    message_id TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    expires INTEGER
);
