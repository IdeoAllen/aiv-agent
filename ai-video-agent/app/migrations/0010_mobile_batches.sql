-- 移动端「成片库」batch + 条目 item（owner 2026-12-12 需求 #5）
-- 幂等：CREATE TABLE IF NOT EXISTS / CREATE INDEX IF NOT EXISTS 可重复执行。
-- 隔离口径：batch/item 均带 owner_user_id，按 uid 过滤，跨用户 404。
-- 状态机：pending（待生成）→ generating（生成中）→ done（完成）/ failed（失败）

CREATE TABLE IF NOT EXISTS mobile_batches (
  id TEXT PRIMARY KEY,
  owner_user_id TEXT,                 -- 多用户态归属；单机态 NULL（SQL 不过滤）
  name TEXT NOT NULL DEFAULT '',
  source_kind TEXT NOT NULL DEFAULT 'keyword',  -- keyword | link
  source_text TEXT NOT NULL DEFAULT '',
  item_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_mobile_batches_owner
  ON mobile_batches(owner_user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS mobile_items (
  id TEXT PRIMARY KEY,
  batch_id TEXT NOT NULL,
  owner_user_id TEXT,
  title TEXT NOT NULL DEFAULT '',
  script TEXT NOT NULL DEFAULT '',      -- 口播文案（生成时写入 projects.rewritten_text）
  status TEXT NOT NULL DEFAULT 'pending',  -- pending | generating | done | failed
  project_id TEXT,                      -- 一键生成时关联的 projects.id
  video_path TEXT,                      -- 成片相对路径（回填自 projects.video_path）
  error TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_mobile_items_batch ON mobile_items(batch_id);
CREATE INDEX IF NOT EXISTS idx_mobile_items_owner
  ON mobile_items(owner_user_id, status);
CREATE INDEX IF NOT EXISTS idx_mobile_items_project ON mobile_items(project_id);
