-- 在 app 里画桌宠 (nest.core.pet_art): a companion's desktop pet drawn as five pose sheets, cut into frames by
-- nest. The pictures live in data/pet-art/<id>/; what is on the desktop is the copy made at 「放到桌面上」
-- (live_rev counts those), so drawing again does not change her there.
CREATE TABLE pet_art (
    id         INTEGER PRIMARY KEY,
    bot_id     TEXT NOT NULL,
    label      TEXT NOT NULL,                  -- the skin's name in her menu, 「画的 · 像素」
    rendering  TEXT NOT NULL,                  -- pixel | smooth
    extra      TEXT NOT NULL DEFAULT '',       -- 另外的要求
    has_ref    INTEGER NOT NULL DEFAULT 0,     -- a full-body picture of hers to draw from, besides her avatar
    draft_rev  INTEGER NOT NULL DEFAULT 0,     -- goes up whenever the draft changes
    live_rev   INTEGER NOT NULL DEFAULT 0,     -- 0: not on the desktop yet
    live_at    REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX pet_art_bot ON pet_art (bot_id);

CREATE TABLE pet_art_sheets (
    id         INTEGER PRIMARY KEY,
    art_id     INTEGER NOT NULL REFERENCES pet_art (id) ON DELETE CASCADE,
    position   INTEGER NOT NULL,               -- 1..5, the sheets of nest.core.pet_art.SHEETS
    state      TEXT NOT NULL DEFAULT 'empty',  -- empty | queued | drawing | cutting | done | failed | paused
    source     TEXT NOT NULL DEFAULT '',       -- drawn | upload
    painter    TEXT NOT NULL DEFAULT '',       -- the 画法 it was drawn with; '' when uploaded
    note       TEXT NOT NULL DEFAULT '',       -- what the 画法 could not do (Drawn.note), shown as it is
    approved   INTEGER NOT NULL DEFAULT 0,     -- sheet 1: 「就这样」
    locked     INTEGER NOT NULL DEFAULT 0,     -- 「全部重画」 leaves it
    error      TEXT NOT NULL DEFAULT '',
    checks     TEXT NOT NULL DEFAULT '[]',     -- what looked wrong when it was cut (JSON list of sentences)
    dropped    TEXT NOT NULL DEFAULT '[]',     -- cells left out of the pet (JSON list of cell numbers)
    updated_at REAL NOT NULL,
    UNIQUE (art_id, position)
);
