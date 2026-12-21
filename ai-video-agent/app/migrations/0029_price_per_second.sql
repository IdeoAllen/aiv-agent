-- 计价口径改成「每秒多少」：销售一句话能说清（标准一秒一毛三 / 加强一秒一毛六 /
-- 高品质一秒八毛）。库里仍存「每分钟积分」，等价换算：78 / 96 / 480。
--   标准 78 积分/分钟 = 1.3 积分/秒 = ¥0.13/秒，成本 ¥4.8/分钟 → 毛利 38.5%
--   加强 96 积分/分钟 = 1.6 积分/秒 = ¥0.16/秒，成本 ¥6.0/分钟 → 毛利 37.5%
--   高品质 480 积分/分钟 = 8 积分/秒 = ¥0.80/秒，成本 ¥30/分钟 → 毛利 37.5%
UPDATE sale_tiers SET points_per_minute = 78 WHERE code = 'ordinary';
UPDATE sale_tiers SET points_per_minute = 96 WHERE code = 'enhanced';
UPDATE sale_tiers SET points_per_minute = 480 WHERE code = 'high_quality';
