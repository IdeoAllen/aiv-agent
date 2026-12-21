-- 0025 定价口径统一：三档的成本 / 售价 / 消耗积分 / 兑换比例与毛利一一对齐。
--
-- 口径（1 元 = 10 积分，官方标准档）：
--   档位        成本(60 秒)  售价      消耗积分   单条毛利   毛利率
--   标准        4.80 元      8 元      80         3.20 元   40%
--   增强        6.00 元      20 元     200        14.00 元  70%
--   专业        30.00 元     50 元     500        20.00 元  40%
--
-- 成本来源：百炼 videoretalk 0.08 元/秒（与 cloud_budget.estimate_cost_milli 一致），
-- OmniHuman 2.0 0.5 元/秒。0013 里标准档写的是 1 元，会把毛利率虚报成 87%，
-- 后台毛利看板会失真，这里按真实引擎单价修正。

UPDATE sale_tiers SET model_cost_cents = 480, updated_at = datetime('now')
 WHERE code = 'ordinary';

UPDATE sale_tiers SET model_cost_cents = 600, updated_at = datetime('now')
 WHERE code = 'enhanced';

UPDATE sale_tiers SET model_cost_cents = 3000, updated_at = datetime('now')
 WHERE code = 'high_quality';

-- 售价必须等于「消耗积分 ÷ 兑换比例」，避免充值套餐与单条售卖两套价。
UPDATE sale_tiers SET point_cost = 80,  unit_price_cents = 800,  updated_at = datetime('now') WHERE code = 'ordinary';
UPDATE sale_tiers SET point_cost = 200, unit_price_cents = 2000, updated_at = datetime('now') WHERE code = 'enhanced';
UPDATE sale_tiers SET point_cost = 500, unit_price_cents = 5000, updated_at = datetime('now') WHERE code = 'high_quality';

-- 兑换比例缺省值落到配置表，后台「兑换比例」输入框与结算口径只有一个来源。
INSERT INTO app_settings(key, value, updated_at)
SELECT 'points_per_yuan', '10', datetime('now')
 WHERE NOT EXISTS (SELECT 1 FROM app_settings WHERE key = 'points_per_yuan');

-- 充值套餐统一按积分口径命名（旧名「标准年包 50 条」与 2000 积分对不上：
-- 50 条 × 80 积分 = 4000 积分）。积分是统一钱包，套餐不再绑定档位。
UPDATE sale_packages
   SET name = '2000 积分（约 25 条标准档）', tier_code = 'ordinary', enabled = 1,
       updated_at = datetime('now')
 WHERE point_amount = 2000 AND price_cents = 20000;

UPDATE sale_packages
   SET name = '3000 积分（约 37 条标准档）', tier_code = 'ordinary', enabled = 1,
       updated_at = datetime('now')
 WHERE point_amount = 3000 AND price_cents = 30000;

UPDATE sale_packages
   SET name = '7000 积分（约 87 条标准档）', tier_code = 'ordinary', enabled = 1,
       updated_at = datetime('now')
 WHERE point_amount = 7000 AND price_cents = 70000;
