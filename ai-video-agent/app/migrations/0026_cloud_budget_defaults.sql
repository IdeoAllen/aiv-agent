-- 0026 云唇形护栏默认值按真实口播时长放宽。
-- 标准档走百炼 videoretalk：0.08 元/秒。出厂值「单条 10 元 / 每日 50 元」
-- 只够 125 秒、约 10 条/天，一条两三分钟的口播就会被自己的预算拦掉（表现为生成失败）。
-- 新默认：单条 20 元（≈250 秒）、每日 300 元（≈62 条标准档）。
-- 只在仍是出厂值时才升级，管理员在后台改过的值一律不动。
UPDATE app_settings SET value = '20000', updated_at = datetime('now')
 WHERE key = 'cloud_job_budget_milli' AND value = '10000';

UPDATE app_settings SET value = '300000', updated_at = datetime('now')
 WHERE key = 'cloud_daily_budget_milli' AND value = '50000';
