-- 用户头像：只存本机文件名（data/avatars/<uid>.<ext>），不存外链与 base64，
-- 避免把大块二进制塞进账号表；没有上传过的账号 avatar 为空，前端回退到首字母。
ALTER TABLE users ADD COLUMN avatar TEXT;
