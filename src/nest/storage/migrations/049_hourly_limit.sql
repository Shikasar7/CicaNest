-- 每小时最多说几次: how many times a bot may answer within an hour, in all its groups and QQ private chats
-- together (one answer sent as a few lines is one). Past it she stays quiet until the hour moves on.
ALTER TABLE bots ADD COLUMN hourly_limit INTEGER NOT NULL DEFAULT 30;
