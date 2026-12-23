-- Keep the send time even after old messages are purged. A legacy boundary without
-- a surviving local anchor retains its id-only semantics until the topic is reset.
ALTER TABLE channels ADD COLUMN topic_at REAL;
UPDATE channels SET topic_at = (
    SELECT sent_at FROM messages WHERE id = channels.topic_from AND channel_id = channels.id
) WHERE topic_from IS NOT NULL;
