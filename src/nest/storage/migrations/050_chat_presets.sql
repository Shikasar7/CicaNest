-- 聊天预设 (nest.core.presets): SillyTavern-style chat completion presets, imported or written in the console.
-- items: the prompt items in order, as JSON (nest.core.presets.PresetItem); notes: what the import could not
-- carry over, as a JSON list of lines. A companion picks one for all her chats (bots.chat_preset_id, NULL:
-- none, her chats put together as before); one in use cannot be deleted (ChatPresetRepo.delete).
CREATE TABLE chat_presets (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,
    items      TEXT NOT NULL DEFAULT '[]',
    notes      TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
ALTER TABLE bots ADD COLUMN chat_preset_id INTEGER REFERENCES chat_presets (id) ON DELETE SET NULL;
