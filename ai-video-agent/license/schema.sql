-- AI 短视频智能体 · SQLite schema v1.1
-- 2026-11-24 依据规格 §13.7：管理员激活码 + BYOK 直连。
-- 一期仅启用 5 张业务表 + licenses；其余 4 张保留 DDL 但不启用、不发请求。

-- ===== 业务表（一期启用，5 张） =====
CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY, title TEXT, douyin_url TEXT, source_text TEXT,
  rewritten_text TEXT, titles_json TEXT, topics_json TEXT,
  video_type TEXT, persona TEXT, language TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, project_id TEXT, stage TEXT, state TEXT,
  profile_source TEXT, provider TEXT, percent REAL, elapsed_ms INTEGER,
  cancel_requested INTEGER DEFAULT 0, error_code TEXT, error_message TEXT,
  upstream_dirty INTEGER DEFAULT 0, created_at TEXT, finished_at TEXT
);
CREATE TABLE IF NOT EXISTS voices (
  id TEXT PRIMARY KEY, name TEXT, local_rvc_path TEXT,
  cloud_voice_ref TEXT,          -- JSON {"provider":"volcengine|dashscope","voice_id":"..."}
  sample_path TEXT, is_default INTEGER DEFAULT 0, created_at TEXT
);
CREATE TABLE IF NOT EXISTS avatars (
  id TEXT PRIMARY KEY, name TEXT, source_video_path TEXT, photo_path TEXT,
  engine TEXT,                   -- musetalk | h3 | echomimic | cloud
  cover_path TEXT, is_default INTEGER DEFAULT 0, created_at TEXT
);
CREATE TABLE IF NOT EXISTS publishes (
  id TEXT PRIMARY KEY, project_id TEXT, platform TEXT, status TEXT,
  title TEXT, topics_json TEXT, video_path TEXT, cover_path TEXT,
  url TEXT, error TEXT, created_at TEXT
);

-- ===== 授权表（一期仅 licenses 启用） =====
CREATE TABLE IF NOT EXISTS licenses (
  id TEXT PRIMARY KEY, license_id TEXT, machine_fp TEXT,
  role TEXT NOT NULL DEFAULT 'admin',   -- 管理员激活码
  tier TEXT, features_json TEXT,
  payload_b64 TEXT NOT NULL, sig_b64 TEXT NOT NULL,
  issued_at TEXT, expire_at TEXT,
  activated_at TEXT, status TEXT DEFAULT 'active'
);

-- ===== 以下 4 张：预留，一期不启用、不写入、不发请求 =====
-- CREATE TABLE IF NOT EXISTS usage_ledger (seq INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT, units REAL, prev_hash TEXT, row_hash TEXT, created_at TEXT);
-- CREATE TABLE IF NOT EXISTS quota (id TEXT PRIMARY KEY, balance_units REAL, updated_at TEXT);
-- CREATE TABLE IF NOT EXISTS agents (id TEXT PRIMARY KEY, agent_id TEXT, superior_id TEXT, pending_units REAL);
-- CREATE TABLE IF NOT EXISTS sync_queue (id TEXT PRIMARY KEY, kind TEXT, payload_json TEXT, state TEXT, created_at TEXT);

CREATE INDEX IF NOT EXISTS idx_jobs_project ON jobs(project_id);
CREATE INDEX IF NOT EXISTS idx_publishes_project ON publishes(project_id);
