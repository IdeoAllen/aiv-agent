-- 销售方案落库：标准 / 增强 / 高级 三档，以及「本机永久授权」商品。
-- 标准 5 元/条、增强 15 元/条、高级 35 元/条；
-- 默认试用 5 / 2 / 1 条；套餐 200/50 条、300/25 条、700/30 条（有效期 1 年）。

UPDATE sale_tiers SET name = '标准', unit_price_cents = 500, default_trial_count = 5,
       updated_at = datetime('now') WHERE code = 'ordinary';
UPDATE sale_tiers SET name = '增强', unit_price_cents = 1500, default_trial_count = 2,
       updated_at = datetime('now') WHERE code = 'enhanced';
UPDATE sale_tiers SET name = '高级', unit_price_cents = 3500, default_trial_count = 1,
       updated_at = datetime('now') WHERE code = 'high_quality';

-- 清掉上一版示例套餐（精确匹配旧条数/价格/有效期，不误删管理员自建套餐）
DELETE FROM sale_packages
 WHERE (tier_code = 'ordinary' AND credit_count = 10 AND price_cents = 4500 AND validity_days = 30)
    OR (tier_code = 'ordinary' AND credit_count = 30 AND price_cents = 12000 AND validity_days = 90)
    OR (tier_code = 'ordinary' AND credit_count = 100 AND price_cents = 35000 AND validity_days = 365)
    OR (tier_code = 'enhanced' AND credit_count = 10 AND price_cents = 9000 AND validity_days = 30)
    OR (tier_code = 'enhanced' AND credit_count = 30 AND price_cents = 24000 AND validity_days = 90)
    OR (tier_code = 'enhanced' AND credit_count = 100 AND price_cents = 70000 AND validity_days = 365)
    OR (tier_code = 'high_quality' AND credit_count = 5 AND price_cents = 18900 AND validity_days = 30)
    OR (tier_code = 'high_quality' AND credit_count = 10 AND price_cents = 35900 AND validity_days = 90)
    OR (tier_code = 'high_quality' AND credit_count = 30 AND price_cents = 99900 AND validity_days = 365);

-- 新套餐：每档一个年包，已存在（同档位同条数同价格）则跳过
INSERT INTO sale_packages
(id, tier_code, name, credit_count, validity_days, price_cents, enabled, created_at, updated_at)
SELECT lower(hex(randomblob(16))), t.tier_code, t.name, t.credit_count, 365, t.price_cents,
       1, datetime('now'), datetime('now')
  FROM (
        SELECT 'ordinary' AS tier_code, '标准年包 50 条' AS name, 50 AS credit_count, 20000 AS price_cents
        UNION ALL SELECT 'enhanced', '增强年包 25 条', 25, 30000
        UNION ALL SELECT 'high_quality', '高配年包 30 条', 30, 70000
       ) AS t
 WHERE NOT EXISTS (SELECT 1 FROM sale_packages p
                    WHERE p.tier_code = t.tier_code AND p.credit_count = t.credit_count
                      AND p.price_cents = t.price_cents);

-- 本机永久授权（买断）商品：单价、显存要求、有效期（0 = 终生）均可由管理员改
CREATE TABLE IF NOT EXISTS sale_license (
  id            TEXT PRIMARY KEY,
  title         TEXT NOT NULL,
  price_cents   INTEGER NOT NULL,
  vram_gb       INTEGER NOT NULL DEFAULT 8,
  validity_days INTEGER NOT NULL DEFAULT 0,
  enabled       INTEGER NOT NULL DEFAULT 1,
  updated_at    TEXT NOT NULL
);

INSERT OR IGNORE INTO sale_license(id, title, price_cents, vram_gb, validity_days, enabled, updated_at)
VALUES ('default', '本机永久授权', 79800, 8, 0, 1, datetime('now'));
