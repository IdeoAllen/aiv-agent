-- 0003: 本地账号库（复刻 4.0 登录页）+ projects/jobs 线性增补列
-- 依据 ADR-0002：验证码不入库（内存 dict + 开发态日志直显），短信/邮件通道二期接 provider。

CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  channel TEXT NOT NULL,             -- 'phone' | 'email'
  account TEXT NOT NULL UNIQUE,      -- 手机号 / 邮箱
  nickname TEXT,
  password_hash TEXT,                -- 可选；验证码登录为主
  created_at TEXT,
  last_login_at TEXT
);

-- projects：产物路径回填列
ALTER TABLE projects ADD COLUMN voice_id TEXT;
ALTER TABLE projects ADD COLUMN avatar_id TEXT;
ALTER TABLE projects ADD COLUMN video_path TEXT;
ALTER TABLE projects ADD COLUMN cover_path TEXT;
ALTER TABLE projects ADD COLUMN srt_path TEXT;
ALTER TABLE projects ADD COLUMN duration REAL;
ALTER TABLE projects ADD COLUMN meta TEXT;             -- JSON 扩展（BGM/字幕样式等）
ALTER TABLE projects ADD COLUMN is_example INTEGER DEFAULT 0;

-- jobs：stage 级缓存与重试
ALTER TABLE jobs ADD COLUMN input_hash TEXT;
ALTER TABLE jobs ADD COLUMN result_json TEXT;
ALTER TABLE jobs ADD COLUMN attempt INTEGER DEFAULT 0;
ALTER TABLE jobs ADD COLUMN mode TEXT DEFAULT 'normal';   -- normal | example
ALTER TABLE jobs ADD COLUMN cache_hit INTEGER DEFAULT 0;
ALTER TABLE jobs ADD COLUMN started_at TEXT;
