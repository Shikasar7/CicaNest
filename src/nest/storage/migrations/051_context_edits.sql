-- 上下文管理: what the companions see of a chat can be changed by hand on the console's 消息记录 page.
-- hidden_at: 不让她们看到 — the message stays in the log (and can be shown again) but no model reads it.
-- edited_at: 改过 — its words were changed by hand; the model reads the new ones.
ALTER TABLE messages ADD COLUMN hidden_at REAL;
ALTER TABLE messages ADD COLUMN edited_at REAL;
-- 新话题: the first message of this channel the companions still read; everything older is left out of
-- their context (and the private chat's note of older talk is cleared when it is set). NULL: all of it.
ALTER TABLE channels ADD COLUMN topic_from INTEGER;
