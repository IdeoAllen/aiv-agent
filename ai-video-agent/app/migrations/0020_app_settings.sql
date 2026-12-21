-- 云成本预算改为管理员可配（原先是 cloud_budget.py 里的硬编码常量）。
-- 未写入值时仍按代码内默认：普通云唇形 10 元/条、50 元/日；
-- 专业档 OmniHuman 60 元/条、200 元/日。
CREATE TABLE IF NOT EXISTS app_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

INSERT OR IGNORE INTO app_settings(key, value, updated_at) VALUES
    ('cloud_job_budget_milli',   '10000', datetime('now')),
    ('cloud_daily_budget_milli', '50000', datetime('now'));
