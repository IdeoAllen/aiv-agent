-- 档位命名与定位：标准 / 增强 / 专业，对应三套不同成本、不同能力的技术实现。
-- 价格、试用、套餐在 0015 已落库，这里只改名称与对用户可见的一句话定位（不含成本信息）。

UPDATE sale_tiers SET name = '标准',
       description = '日常口播，稳定出片',
       updated_at = datetime('now') WHERE code = 'ordinary';
UPDATE sale_tiers SET name = '增强',
       description = '多模型协同，画面更稳',
       updated_at = datetime('now') WHERE code = 'enhanced';
UPDATE sale_tiers SET name = '专业',
       description = '顶配模型，细节最佳',
       updated_at = datetime('now') WHERE code = 'high_quality';
