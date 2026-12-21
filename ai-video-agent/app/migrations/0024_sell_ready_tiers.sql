-- 0024 只售卖「真能出片、且档位之间真有差别」的档位。
-- 现状（2026-12）：标准档走百炼 videoretalk 云唇形；增强档同一个引擎，
-- 客户多花 2.5 倍积分拿到一模一样的成片；专业档要火山 OmniHuman Key，
-- 没配 Key 时预扣积分后必然失败。两者先下架，配好引擎/接入新模型后在
-- 后台「三档售卖」里一键上架即可，数据全部保留。

-- 官方定价（1 元 = 10 积分）：标准 80 积分 / ¥8 一条；增强 200；专业 500。
-- 写死在迁移里，保证新装实例与线上库口径一致（管理员仍可在后台改）。
-- 新用户注册礼：标准档 5 条（5 × 80 = 400 积分）。
UPDATE sale_tiers SET point_cost = 80, unit_price_cents = 800,
       default_trial_count = 5, updated_at = datetime('now')
 WHERE code = 'ordinary';
UPDATE sale_tiers SET point_cost = 200, unit_price_cents = 2000, updated_at = datetime('now')
 WHERE code = 'enhanced';
UPDATE sale_tiers SET point_cost = 500, unit_price_cents = 5000, updated_at = datetime('now')
 WHERE code = 'high_quality';

UPDATE sale_tiers SET enabled = 0, updated_at = datetime('now')
 WHERE code IN ('enhanced', 'high_quality');

UPDATE sale_tiers
   SET description = '日常口播 · 1080×1920 高清 · 云唇形真对口型',
       updated_at = datetime('now')
 WHERE code = 'ordinary';

-- 积分是统一钱包（不绑定档位）：年包改成按积分口径命名，两档都挂在标准档下，
-- 避免「买了高配包却没有高配档可用」。
UPDATE sale_packages
   SET tier_code = 'ordinary',
       name = '年包 4000 积分（约 50 条）',
       enabled = 1,
       updated_at = datetime('now')
 WHERE point_amount = 4000;

UPDATE sale_packages
   SET tier_code = 'ordinary',
       name = '年包 15000 积分（约 187 条）',
       enabled = 1,
       updated_at = datetime('now')
 WHERE point_amount = 15000;

UPDATE sale_packages SET enabled = 0, updated_at = datetime('now')
 WHERE point_amount = 5000;
