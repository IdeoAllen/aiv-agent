-- 0005: 八环节真实闭环（ADR-0008）
-- video_url   ：avatar/editor 真实成片静态 URL
-- cover_url   ：cover 真实封面静态 URL
-- publish_json：publisher 真实发布状态（发布包/已发布/标题话题）
-- 三列均可空，旧项目与离线示例不受影响。

ALTER TABLE projects ADD COLUMN video_url TEXT;
ALTER TABLE projects ADD COLUMN cover_url TEXT;
ALTER TABLE projects ADD COLUMN publish_json TEXT;
