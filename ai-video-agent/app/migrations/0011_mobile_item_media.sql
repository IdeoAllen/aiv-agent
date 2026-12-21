-- 移动端条目保存本次生成使用的用户形象与声音；NULL 表示明确使用系统默认。
-- 迁移执行器会忽略 duplicate column，兼容已手工补列的数据库。

ALTER TABLE mobile_items ADD COLUMN voice_id TEXT;
ALTER TABLE mobile_items ADD COLUMN avatar_id TEXT;
