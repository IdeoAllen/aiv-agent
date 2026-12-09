-- ADR-0117 · 多用户资源归属（owner 2026-12-05「开工」授权的自创扩展）
-- 幂等：全部 ALTER / CREATE INDEX IF NOT EXISTS / UPDATE 可重复执行；
-- migrate() 逐语句执行且忽略 "duplicate column"，老库升级零破坏。
-- 口径收敛：只给 4 张「可直接按 id 访问」的表加 owner_user_id；
-- jobs/publishes/inspirations/stage_metrics/publish_metrics/recycles 一律经
-- project_id 在 HTTP 入口反查归属（见 app/identity.py::assert_project），
-- 避免逐表改 SQL 伤及 scheduler 线性流水线（已验证 92/92 基线）。

ALTER TABLE projects ADD COLUMN owner_user_id TEXT;
ALTER TABLE jobs ADD COLUMN owner_user_id TEXT;
ALTER TABLE voices ADD COLUMN owner_user_id TEXT;
ALTER TABLE avatars ADD COLUMN owner_user_id TEXT;

CREATE INDEX IF NOT EXISTS idx_projects_owner ON projects(owner_user_id);
CREATE INDEX IF NOT EXISTS idx_jobs_owner ON jobs(owner_user_id);
CREATE INDEX IF NOT EXISTS idx_voices_owner ON voices(owner_user_id);
CREATE INDEX IF NOT EXISTS idx_avatars_owner ON avatars(owner_user_id);

-- 存量回填：全部归种子默认账号（零配置本机版账号），老数据一条不丢。
-- 单机模式 SQL 不加过滤，回填值不影响任何既有行为；开启 AIV_MULTI_USER 后
-- 这些存量项目/音色/形象自动归属默认账号，可正常登录查看。
UPDATE projects SET owner_user_id = (SELECT id FROM users WHERE account = 'review_v9' LIMIT 1)
 WHERE owner_user_id IS NULL;
UPDATE jobs SET owner_user_id = (SELECT id FROM users WHERE account = 'review_v9' LIMIT 1)
 WHERE owner_user_id IS NULL;
UPDATE voices SET owner_user_id = (SELECT id FROM users WHERE account = 'review_v9' LIMIT 1)
 WHERE owner_user_id IS NULL;
UPDATE avatars SET owner_user_id = (SELECT id FROM users WHERE account = 'review_v9' LIMIT 1)
 WHERE owner_user_id IS NULL;
