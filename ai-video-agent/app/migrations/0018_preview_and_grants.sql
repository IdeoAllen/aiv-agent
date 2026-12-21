-- 预览版与成片分离：projects 增加 preview_url；下载改为一次性签名短链。
ALTER TABLE projects ADD COLUMN preview_url TEXT;

CREATE TABLE IF NOT EXISTS download_grants (
  id         TEXT PRIMARY KEY,
  uid        TEXT NOT NULL,
  project_id TEXT NOT NULL,
  kind       TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  used_at    TEXT
);

CREATE INDEX IF NOT EXISTS idx_download_grants_uid ON download_grants(uid, expires_at);
