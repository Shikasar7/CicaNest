-- 表情回应 (nest.core.reactions): an emoji stuck on a message, by her or by someone else. Kept by the message's
-- external id, the way platforms name it, so a 桌面群's copies of one message (one external id, a row in
-- every member's channel) each get theirs. Removed with the message (MessageStore.purge).
CREATE TABLE reactions (
    id          INTEGER PRIMARY KEY,
    channel_id  INTEGER NOT NULL REFERENCES channels (id) ON DELETE CASCADE,
    external_id TEXT NOT NULL,                       -- the message reacted to
    sender_id   TEXT NOT NULL,
    sender_name TEXT NOT NULL,
    from_self   INTEGER NOT NULL,                    -- 1: this channel's own account put it there
    emoji       TEXT NOT NULL,
    created_at  REAL NOT NULL,
    UNIQUE (channel_id, external_id, sender_id, emoji)
);
