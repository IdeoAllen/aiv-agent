-- 订单商品类型：credits=条数/套餐，license=买断授权（到账后签发激活码）。
ALTER TABLE orders ADD COLUMN product_type TEXT NOT NULL DEFAULT 'credits';
ALTER TABLE orders ADD COLUMN license_code TEXT;
ALTER TABLE orders ADD COLUMN machine_fp TEXT;

CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status, created_at DESC);
