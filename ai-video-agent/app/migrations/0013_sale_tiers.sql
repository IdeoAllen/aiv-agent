-- 三档按条售卖：档位、套餐、试用、付费批次、扣费凭据与订单。
ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'user';
ALTER TABLE jobs ADD COLUMN tier_code TEXT NOT NULL DEFAULT 'ordinary';
ALTER TABLE jobs ADD COLUMN charge_id TEXT;
ALTER TABLE mobile_items ADD COLUMN tier_code TEXT NOT NULL DEFAULT 'ordinary';

CREATE TABLE IF NOT EXISTS sale_tiers (
  code TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  model_code TEXT NOT NULL DEFAULT '',
  model_cost_cents INTEGER NOT NULL DEFAULT 0,
  unit_price_cents INTEGER NOT NULL DEFAULT 0,
  default_trial_count INTEGER NOT NULL DEFAULT 0,
  enabled INTEGER NOT NULL DEFAULT 0,
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

INSERT OR IGNORE INTO sale_tiers
(code, name, description, model_code, model_cost_cents, unit_price_cents,
 default_trial_count, enabled, sort_order, created_at, updated_at)
VALUES
('ordinary', '普通', '基础数字人口播效果', 'default', 100, 500, 0, 1, 1, datetime('now'), datetime('now')),
('enhanced', '加强', '增强唇形同步效果', 'dashscope_lipsync', 600, 1000, 0, 0, 2, datetime('now'), datetime('now')),
('high_quality', '高品质', '高品质数字人效果', 'omnihuman_2', 3000, 3990, 0, 0, 3, datetime('now'), datetime('now'));

UPDATE users SET role='admin' WHERE account='review_v9'
  AND NOT EXISTS (SELECT 1 FROM users WHERE role='admin');

CREATE TABLE IF NOT EXISTS sale_packages (
  id TEXT PRIMARY KEY,
  tier_code TEXT NOT NULL,
  name TEXT NOT NULL,
  credit_count INTEGER NOT NULL,
  validity_days INTEGER NOT NULL,
  price_cents INTEGER NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY (tier_code) REFERENCES sale_tiers(code)
);

CREATE TABLE IF NOT EXISTS trial_quotas (
  user_id TEXT NOT NULL,
  tier_code TEXT NOT NULL,
  balance INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (user_id, tier_code),
  FOREIGN KEY (user_id) REFERENCES users(id),
  FOREIGN KEY (tier_code) REFERENCES sale_tiers(code)
);

CREATE TABLE IF NOT EXISTS credit_batches (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  tier_code TEXT NOT NULL,
  total_count INTEGER NOT NULL,
  remaining_count INTEGER NOT NULL,
  source_type TEXT NOT NULL,
  source_id TEXT,
  purchased_at TEXT NOT NULL,
  expires_at TEXT,
  FOREIGN KEY (user_id) REFERENCES users(id),
  FOREIGN KEY (tier_code) REFERENCES sale_tiers(code)
);

CREATE TABLE IF NOT EXISTS reservations (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  tier_code TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'reserved',
  created_at TEXT NOT NULL,
  resolved_at TEXT,
  FOREIGN KEY (user_id) REFERENCES users(id),
  FOREIGN KEY (tier_code) REFERENCES sale_tiers(code)
);

CREATE TABLE IF NOT EXISTS reservation_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  reservation_id TEXT NOT NULL,
  source_type TEXT NOT NULL,
  source_id TEXT,
  quantity INTEGER NOT NULL,
  restored_quantity INTEGER NOT NULL DEFAULT 0,
  FOREIGN KEY (reservation_id) REFERENCES reservations(id)
);

CREATE TABLE IF NOT EXISTS orders (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  tier_code TEXT NOT NULL,
  package_id TEXT,
  credit_count INTEGER NOT NULL,
  validity_days INTEGER NOT NULL DEFAULT 0,
  quantity INTEGER NOT NULL DEFAULT 1,
  unit_price_cents INTEGER NOT NULL,
  total_amount_cents INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  payment_provider TEXT NOT NULL,
  provider_trade_no TEXT,
  created_at TEXT NOT NULL,
  paid_at TEXT,
  FOREIGN KEY (user_id) REFERENCES users(id),
  FOREIGN KEY (tier_code) REFERENCES sale_tiers(code),
  FOREIGN KEY (package_id) REFERENCES sale_packages(id)
);

CREATE TABLE IF NOT EXISTS payment_events (
  event_id TEXT PRIMARY KEY,
  order_id TEXT NOT NULL,
  provider TEXT NOT NULL,
  processed_at TEXT NOT NULL,
  FOREIGN KEY (order_id) REFERENCES orders(id)
);

CREATE TABLE IF NOT EXISTS admin_audit (
  id TEXT PRIMARY KEY,
  admin_uid TEXT NOT NULL,
  action TEXT NOT NULL,
  target_type TEXT NOT NULL,
  target_id TEXT NOT NULL,
  before_json TEXT NOT NULL DEFAULT '{}',
  after_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_packages_tier ON sale_packages(tier_code, enabled);
CREATE INDEX IF NOT EXISTS idx_credit_batches_spend ON credit_batches(user_id, tier_code, expires_at);
CREATE INDEX IF NOT EXISTS idx_reservations_owner ON reservations(user_id, tier_code, status);
CREATE INDEX IF NOT EXISTS idx_reservation_items_charge ON reservation_items(reservation_id);
CREATE INDEX IF NOT EXISTS idx_orders_owner ON orders(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_orders_provider_trade ON orders(payment_provider, provider_trade_no);
CREATE INDEX IF NOT EXISTS idx_admin_audit_created ON admin_audit(created_at DESC);
