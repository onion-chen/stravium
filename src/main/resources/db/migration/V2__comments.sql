-- 表与字段中文注释（遵循 Google 数据库设计规范的可读性要求）

COMMENT ON TABLE users IS '管理员账号表';
COMMENT ON COLUMN users.id IS '主键';
COMMENT ON COLUMN users.username IS '登录用户名';
COMMENT ON COLUMN users.password_hash IS 'BCrypt 口令哈希';
COMMENT ON COLUMN users.created_at IS '创建时间';

COMMENT ON TABLE posts IS '文章表';
COMMENT ON COLUMN posts.id IS '主键';
COMMENT ON COLUMN posts.slug IS 'URL 友好唯一标识';
COMMENT ON COLUMN posts.title IS '标题';
COMMENT ON COLUMN posts.summary IS '摘要';
COMMENT ON COLUMN posts.content_md IS 'Markdown 正文';
COMMENT ON COLUMN posts.cover_url IS '封面图地址';
COMMENT ON COLUMN posts.status IS '状态：draft 草稿 / published 已发布';
COMMENT ON COLUMN posts.published_at IS '发布时间';
COMMENT ON COLUMN posts.view_count IS '浏览量';
COMMENT ON COLUMN posts.reading_minutes IS '预计阅读分钟数';
COMMENT ON COLUMN posts.created_at IS '创建时间';
COMMENT ON COLUMN posts.updated_at IS '更新时间';

COMMENT ON TABLE tags IS '标签表';
COMMENT ON COLUMN tags.id IS '主键';
COMMENT ON COLUMN tags.name IS '标签名';
COMMENT ON COLUMN tags.slug IS 'URL 友好唯一标识';

COMMENT ON TABLE post_tags IS '文章-标签关联表';
COMMENT ON COLUMN post_tags.post_id IS '文章 ID';
COMMENT ON COLUMN post_tags.tag_id IS '标签 ID';

COMMENT ON TABLE post_locations IS '文章写作足迹点表（1:1 文章）';
COMMENT ON COLUMN post_locations.post_id IS '文章 ID（主键）';
COMMENT ON COLUMN post_locations.place_name IS '地点名';
COMMENT ON COLUMN post_locations.lng IS '经度';
COMMENT ON COLUMN post_locations.lat IS '纬度';
COMMENT ON COLUMN post_locations.geom IS '地理点（由触发器写入，WGS84）';
COMMENT ON COLUMN post_locations.created_at IS '创建时间';

COMMENT ON TABLE projects IS '项目作品集表';
COMMENT ON COLUMN projects.id IS '主键';
COMMENT ON COLUMN projects.slug IS 'URL 友好唯一标识';
COMMENT ON COLUMN projects.name IS '项目名';
COMMENT ON COLUMN projects.summary IS '摘要';
COMMENT ON COLUMN projects.description_md IS 'Markdown 详情';
COMMENT ON COLUMN projects.cover_url IS '封面图地址';
COMMENT ON COLUMN projects.tech_stack IS '技术栈标签数组';
COMMENT ON COLUMN projects.repo_url IS '仓库地址';
COMMENT ON COLUMN projects.demo_url IS '演示地址';
COMMENT ON COLUMN projects.sort_order IS '排序值（升序）';
COMMENT ON COLUMN projects.featured IS '是否精选';
COMMENT ON COLUMN projects.created_at IS '创建时间';
COMMENT ON COLUMN projects.updated_at IS '更新时间';
