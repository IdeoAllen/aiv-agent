-- 0006: 双闭环数据层（设计稿 v0.2 / ADR-0029）
-- 幂等约束：全部 CREATE TABLE IF NOT EXISTS / CREATE VIEW IF NOT EXISTS / 可空 ALTER；
-- 不含函数体与触发器，满足 db._split_statements() 去整行注释后按分号逐条执行。
-- 本文件一次性建好 P0~P2 的全部表、列、索引与视图；P0 仅启用 stage_metrics，
-- 其余表「已建未写入」，状态如实登记在 capabilities.json 的 closed_loop 段，不冒充已实现。
-- 迁移按文件名排序执行，0006 排在 0005 之后；旧库升级按名跳过 + duplicate column 忽略。

-- 1) 爆款拆解记录（输入端，P1 启用）：一条被拆解的爆款 = 一行
CREATE TABLE IF NOT EXISTS inspirations (
  id TEXT PRIMARY KEY,
  project_id TEXT,
  source_platform TEXT,
  source_url TEXT,
  input_kind TEXT,
  raw_excerpt TEXT,
  hook_type TEXT,
  hook_text TEXT,
  structure_json TEXT,
  pacing_json TEXT,
  emotion TEXT,
  keywords_json TEXT,
  duration_sec REAL,
  highlight_json TEXT,
  reusable_template TEXT,
  engine TEXT,
  created_at TEXT
);

-- 2) 环节参数与产物快照（P0 启用）：补 jobs 的不足，不改写 jobs 写入逻辑
CREATE TABLE IF NOT EXISTS stage_metrics (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  job_id TEXT,
  stage TEXT NOT NULL,
  params_json TEXT,
  artifacts_json TEXT,
  spec_json TEXT,
  impl TEXT,
  provider TEXT,
  elapsed_ms INTEGER,
  cache_hit INTEGER DEFAULT 0,
  error_code TEXT,
  created_at TEXT
);

-- 3) 发布结果扩展字段（启用 0001 已有 publishes 表语义，P2 写入）
ALTER TABLE publishes ADD COLUMN post_id TEXT;
ALTER TABLE publishes ADD COLUMN published_at TEXT;
ALTER TABLE publishes ADD COLUMN dry_run INTEGER DEFAULT 0;

-- 4) 效果指标快照（时间序列，一条成片可多次采集，P2 启用）
CREATE TABLE IF NOT EXISTS publish_metrics (
  id TEXT PRIMARY KEY,
  publish_id TEXT,
  project_id TEXT NOT NULL,
  platform TEXT NOT NULL,
  views INTEGER,
  likes INTEGER,
  shares INTEGER,
  comments INTEGER,
  favorites INTEGER,
  followers_delta INTEGER,
  snapshot_at TEXT,
  source TEXT,
  note TEXT,
  created_at TEXT
);

-- 5) 既有表增补：回连拆解基准（不新建第 6 章，避免动 CHAPTERS）
ALTER TABLE projects ADD COLUMN inspiration_id TEXT;

-- 6) 索引
CREATE INDEX IF NOT EXISTS idx_inspirations_project ON inspirations(project_id);
CREATE INDEX IF NOT EXISTS idx_stage_metrics_project ON stage_metrics(project_id, stage);
CREATE INDEX IF NOT EXISTS idx_publish_metrics_project ON publish_metrics(project_id, snapshot_at);

-- 7) 对标视图（最后创建，确保依赖的表与列全部就绪；空结果是合法状态）
CREATE VIEW IF NOT EXISTS v_benchmark AS
SELECT i.id AS inspiration_id, i.hook_type, i.emotion, i.duration_sec AS ref_duration,
       p.id AS project_id, pm.platform, MAX(pm.views) AS views,
       MAX(pm.likes) AS likes, MAX(pm.shares) AS shares,
       COUNT(DISTINCT pm.id) AS snapshots
FROM inspirations i
JOIN projects p ON p.inspiration_id = i.id
LEFT JOIN publish_metrics pm ON pm.project_id = p.id
GROUP BY i.id, p.id, pm.platform;
