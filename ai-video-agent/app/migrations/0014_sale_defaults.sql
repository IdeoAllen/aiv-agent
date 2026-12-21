-- 开箱可用配置：三档默认试用 + 三档套餐示例。
-- 只在「尚未被管理员配置过」的实例上生效，不覆盖已有配置（可重复升级）。
-- 注意：不改变上架状态。未验证模型（加强/高品质）按契约保持下架，由管理员确认后手动开启。

-- 1) 默认试用条数：仅当仍为 0 时写入（保留管理员改过的值）
UPDATE sale_tiers SET default_trial_count = 3, updated_at = datetime('now')
 WHERE code = 'ordinary' AND default_trial_count = 0;
UPDATE sale_tiers SET default_trial_count = 2, updated_at = datetime('now')
 WHERE code = 'enhanced' AND default_trial_count = 0;
UPDATE sale_tiers SET default_trial_count = 1, updated_at = datetime('now')
 WHERE code = 'high_quality' AND default_trial_count = 0;

-- 2) 套餐示例：整表为空时一次性写入九条（已有套餐则整段跳过）
INSERT INTO sale_packages
(id, tier_code, name, credit_count, validity_days, price_cents, enabled, created_at, updated_at)
SELECT lower(hex(randomblob(16))), t.tier_code, t.name, t.credit_count, t.validity_days,
       t.price_cents, 1, datetime('now'), datetime('now')
  FROM (
        SELECT 'ordinary' AS tier_code, '体验包' AS name, 10 AS credit_count, 30 AS validity_days, 4500 AS price_cents
        UNION ALL SELECT 'ordinary', '常用包', 30, 90, 12000
        UNION ALL SELECT 'ordinary', '批量包', 100, 365, 35000
        UNION ALL SELECT 'enhanced', '体验包', 10, 30, 9000
        UNION ALL SELECT 'enhanced', '常用包', 30, 90, 24000
        UNION ALL SELECT 'enhanced', '批量包', 100, 365, 70000
        UNION ALL SELECT 'high_quality', '体验包', 5, 30, 18900
        UNION ALL SELECT 'high_quality', '常用包', 10, 90, 35900
        UNION ALL SELECT 'high_quality', '批量包', 30, 365, 99900
       ) AS t
 WHERE NOT EXISTS (SELECT 1 FROM sale_packages);
