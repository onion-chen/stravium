-- Flyway 自身的迁移历史表补充中文注释（表由 Flyway 自动创建与维护）

COMMENT ON TABLE flyway_schema_history IS 'Flyway 数据库迁移历史表（由 Flyway 自动维护）';
COMMENT ON COLUMN flyway_schema_history.installed_rank IS '执行序号（主键）';
COMMENT ON COLUMN flyway_schema_history.version IS '迁移版本号';
COMMENT ON COLUMN flyway_schema_history.description IS '迁移描述';
COMMENT ON COLUMN flyway_schema_history.type IS '迁移类型';
COMMENT ON COLUMN flyway_schema_history.script IS '迁移脚本文件名';
COMMENT ON COLUMN flyway_schema_history.checksum IS '脚本校验和';
COMMENT ON COLUMN flyway_schema_history.installed_by IS '执行者';
COMMENT ON COLUMN flyway_schema_history.installed_on IS '执行时间';
COMMENT ON COLUMN flyway_schema_history.execution_time IS '执行耗时（毫秒）';
COMMENT ON COLUMN flyway_schema_history.success IS '是否执行成功';
