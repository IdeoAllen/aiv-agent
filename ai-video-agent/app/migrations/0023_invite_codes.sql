-- 0023 邀请码：Web 版（saas）注册必须持码，一码一人，注册时原子占用。
CREATE TABLE IF NOT EXISTS invite_codes (
    code TEXT PRIMARY KEY,
    note TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT '',
    used_by TEXT,
    used_at TEXT,
    disabled INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_invite_codes_used ON invite_codes(used_by);
