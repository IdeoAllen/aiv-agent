-- ADR-0124 扩展 · 按条售卖：用户额度 + 兑换码（owner 2026-12-12 需求）
-- 幂等：ALTER / CREATE TABLE IF NOT EXISTS / CREATE INDEX IF NOT EXISTS 可重复执行；
-- migrate() 逐语句执行且忽略 "duplicate column"，老库升级零破坏。
-- 隔离口径：额度挂 users 表（按 uid 主键直接取，天然不可越权）；
-- 兑换码为全局运营表，核销时写入 owner_user_id 绑定用户。

-- 用户额度：一条完整成片 = 扣 1
ALTER TABLE users ADD COLUMN credits_balance INTEGER DEFAULT 0;
-- 是否已发放过初始试用条数（避免重复发放；0=未发放 1=已发放）
ALTER TABLE users ADD COLUMN credits_granted INTEGER DEFAULT 0;
ALTER TABLE users ADD COLUMN credits_updated_at TEXT;

-- 兑换码（运营后台签发，用户核销充值）
CREATE TABLE IF NOT EXISTS redemption_codes (
  code TEXT PRIMARY KEY,
  value INTEGER NOT NULL,            -- 面值：条数
  status TEXT NOT NULL DEFAULT 'unused',   -- unused | used | void
  owner_user_id TEXT,                -- 核销绑定的用户 id
  batch_id TEXT,                     -- 同批签发标识
  created_at TEXT NOT NULL,
  used_at TEXT,
  note TEXT
);

CREATE INDEX IF NOT EXISTS idx_redemption_status ON redemption_codes(status);
CREATE INDEX IF NOT EXISTS idx_redemption_owner ON redemption_codes(owner_user_id);
CREATE INDEX IF NOT EXISTS idx_redemption_batch ON redemption_codes(batch_id);
