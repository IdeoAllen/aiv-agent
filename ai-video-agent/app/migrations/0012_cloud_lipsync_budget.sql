-- 云唇形费用护栏：提交付费任务前登记保守预估成本。
-- job_id 汇总单条任务（含降级/重试）；billing_day 汇总全局自然日预算。
CREATE TABLE IF NOT EXISTS cloud_lipsync_costs (
  id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL,
  provider TEXT NOT NULL,
  duration_ms INTEGER NOT NULL,
  cost_milli_cny INTEGER NOT NULL,
  billing_day TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cloud_lipsync_costs_job
  ON cloud_lipsync_costs(job_id);
CREATE INDEX IF NOT EXISTS idx_cloud_lipsync_costs_day
  ON cloud_lipsync_costs(billing_day);
