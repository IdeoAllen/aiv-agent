-- 站内积分：统一钱包 + 流水。1 元 = 10 积分（app_settings.points_per_yuan 可改）。
-- 积分是虚拟货币：整数、非负、永久有效（无有效期字段）；充值/消费/退款全部落流水，
-- 流水 ref_type + ref_id + reason 唯一，保证重复回调 / 重复退款不重复加减。

CREATE TABLE IF NOT EXISTS points_wallets (
  user_id    TEXT PRIMARY KEY,
  balance    INTEGER NOT NULL DEFAULT 0 CHECK (balance >= 0),
  updated_at TEXT NOT NULL,
  FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS points_ledger (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id       TEXT NOT NULL,
  delta         INTEGER NOT NULL,
  balance_after INTEGER NOT NULL,
  reason        TEXT NOT NULL,
  ref_type      TEXT,
  ref_id        TEXT,
  note          TEXT NOT NULL DEFAULT '',
  created_at    TEXT NOT NULL,
  FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE INDEX IF NOT EXISTS idx_points_ledger_user ON points_ledger(user_id, id DESC);

CREATE UNIQUE INDEX IF NOT EXISTS idx_points_ledger_ref
  ON points_ledger(ref_type, ref_id, reason) WHERE ref_id IS NOT NULL;

INSERT OR IGNORE INTO app_settings(key, value, updated_at)
  VALUES ('points_per_yuan', '10', datetime('now'));

ALTER TABLE sale_tiers ADD COLUMN point_cost INTEGER NOT NULL DEFAULT 0;

UPDATE sale_tiers SET point_cost = CAST(unit_price_cents / 10 AS INTEGER) WHERE point_cost = 0;

ALTER TABLE sale_packages ADD COLUMN point_amount INTEGER NOT NULL DEFAULT 0;

UPDATE sale_packages SET point_amount = CAST(price_cents / 10 AS INTEGER) WHERE point_amount = 0;

ALTER TABLE orders ADD COLUMN points INTEGER NOT NULL DEFAULT 0;

UPDATE orders SET points = CAST(total_amount_cents / 10 AS INTEGER) WHERE points = 0;

ALTER TABLE reservations ADD COLUMN points_cost INTEGER NOT NULL DEFAULT 0;

-- 历史余额折算：未用试用、未用套餐条数、旧版按条余额，都按对应档位积分单价并入钱包。
INSERT INTO points_wallets(user_id, balance, updated_at)
SELECT tq.user_id, SUM(tq.balance * st.point_cost), datetime('now')
  FROM trial_quotas tq JOIN sale_tiers st ON st.code = tq.tier_code
 WHERE tq.balance > 0
 GROUP BY tq.user_id
ON CONFLICT(user_id) DO UPDATE SET balance = balance + excluded.balance,
  updated_at = excluded.updated_at;

INSERT INTO points_wallets(user_id, balance, updated_at)
SELECT cb.user_id, SUM(cb.remaining_count * st.point_cost), datetime('now')
  FROM credit_batches cb JOIN sale_tiers st ON st.code = cb.tier_code
 WHERE cb.remaining_count > 0
 GROUP BY cb.user_id
ON CONFLICT(user_id) DO UPDATE SET balance = balance + excluded.balance,
  updated_at = excluded.updated_at;

INSERT INTO points_wallets(user_id, balance, updated_at)
SELECT u.id,
       COALESCE(u.credits_balance, 0) * (SELECT point_cost FROM sale_tiers WHERE code = 'ordinary'),
       datetime('now')
  FROM users u
 WHERE COALESCE(u.credits_balance, 0) > 0
ON CONFLICT(user_id) DO UPDATE SET balance = balance + excluded.balance,
  updated_at = excluded.updated_at;

INSERT INTO points_ledger(user_id, delta, balance_after, reason, ref_type, ref_id, note, created_at)
SELECT user_id, balance, balance, 'migrate', 'migration', user_id, '历史余额折算为积分', datetime('now')
  FROM points_wallets
 WHERE balance > 0;

UPDATE trial_quotas SET balance = 0, updated_at = datetime('now') WHERE balance > 0;

UPDATE credit_batches SET remaining_count = 0 WHERE remaining_count > 0;

UPDATE users SET credits_balance = 0, credits_updated_at = datetime('now')
 WHERE COALESCE(credits_balance, 0) > 0;
