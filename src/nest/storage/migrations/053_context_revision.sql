-- An in-flight note must not outlive edits or a topic reset (which deletes the note row).
ALTER TABLE channels ADD COLUMN context_revision INTEGER NOT NULL DEFAULT 0;
