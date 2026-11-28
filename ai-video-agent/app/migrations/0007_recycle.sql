-- 0007: 双闭环业务环 · 对标再拆解回收（ADR-0040）
-- 设计依据：docs/双闭环缺口专项设计_20261127.md、ADR-0038（P2 数据能力）。
-- 幂等约束：全部 CREATE TABLE IF NOT EXISTS / CREATE INDEX IF NOT EXISTS；
-- 不含函数体与触发器，满足 db._split_statements() 去整行注释后按分号逐条执行。
-- 迁移按文件名排序执行，0007 排在 0006 之后；旧库升级按名跳过，新库顺序建表。
-- 语义：一条 recycles = 一次「对标榜首 -> 继承拆解特征 -> 生成新一轮生产起点」。
-- 去重键 dedupe_key 保证同一批效果快照只回收一次；新快照进来后可再次回收。

-- 1) 回收记录（业务闭环首尾闭合点，可追溯）
CREATE TABLE IF NOT EXISTS recycles (
  id TEXT PRIMARY KEY,
  source_inspiration_id TEXT NOT NULL,
  source_project_id TEXT NOT NULL,
  platform TEXT,
  score_views INTEGER,
  score_likes INTEGER,
  score_shares INTEGER,
  score_snapshots INTEGER,
  snapshot_at TEXT,
  new_inspiration_id TEXT NOT NULL,
  new_project_id TEXT NOT NULL,
  hook_type TEXT,
  emotion TEXT,
  ref_duration REAL,
  reusable_template TEXT,
  dedupe_key TEXT NOT NULL UNIQUE,
  created_at TEXT
);

-- 2) 索引：按来源拆解追溯 / 按新项目回查 / 按时间倒序
CREATE INDEX IF NOT EXISTS idx_recycles_source ON recycles(source_inspiration_id, created_at);
CREATE INDEX IF NOT EXISTS idx_recycles_new_project ON recycles(new_project_id);
CREATE INDEX IF NOT EXISTS idx_recycles_created ON recycles(created_at);
