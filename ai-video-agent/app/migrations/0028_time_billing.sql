-- 按成片时长计费（2026-12-18 拍板）：档位只维护一个「每分钟积分」单价，
-- 生成价 = 每分钟积分 × 成片真实秒数 ÷ 60，全档位同一口径。
-- point_cost 保留为「单次充值默认积分」，不再参与生成计费。
ALTER TABLE sale_tiers ADD COLUMN points_per_minute INTEGER NOT NULL DEFAULT 0;

-- 官方定价：按「35% 毛利保底、不高于原价」折算到分钟
-- 标准 80（成本 4.8 元/分 → 毛利 40%）/ 加强 100（成本 6 元/分 → 40%）/
-- 高品质 480（成本 30 元/分 → 37.5%）
UPDATE sale_tiers SET points_per_minute = 80 WHERE code = 'ordinary';
UPDATE sale_tiers SET points_per_minute = 100 WHERE code = 'enhanced';
UPDATE sale_tiers SET points_per_minute = 480 WHERE code = 'high_quality';

-- 一次生成的真实成片秒数（成功后回填）与下单时的单价快照：
-- 后台调价只影响新单，在途订单仍按当时的单价结算。
ALTER TABLE reservations ADD COLUMN seconds REAL;
ALTER TABLE reservations ADD COLUMN price_per_minute INTEGER;
