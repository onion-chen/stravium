#!/bin/sh
# 仅用于单机 docker compose 联调首次初始化（空数据卷）。
# 生产环境的账号、只读从库、schema 与数据由控制面 / DBA 管理，本脚本不会在已有数据卷上执行。
# V3 三层 Schema：public 认证表不向本服务授权；仅 gis_core 两张元数据表 + gis_data.*。
# 若初始化时控制面尚未执行 V3 迁移，gis_core 两张表可能还不存在；迁移完成后由管理员重跑本脚本
# （或等价 GRANT）补授 SELECT；gis_data 的未来表由默认权限自动授予 SELECT。
set -eu

psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" \
  --set=ro_user="$PG_READ_USER" \
  --set=ro_password="$PG_READ_PASSWORD" \
  --set=app_db="$POSTGRES_DB" <<'EOSQL'
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'ro_user', :'ro_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'ro_user')
\gexec
ALTER ROLE :"ro_user" SET default_transaction_read_only = on;
GRANT CONNECT ON DATABASE :"app_db" TO :"ro_user";
CREATE SCHEMA IF NOT EXISTS gis_core;
CREATE SCHEMA IF NOT EXISTS gis_data;
GRANT USAGE ON SCHEMA gis_core, gis_data TO :"ro_user";
-- 两张控制面元数据表均可解析时才授权（兼容全新库先初始化角色、后跑控制面迁移的顺序）。
SELECT (to_regclass('gis_core.gis_layers') IS NOT NULL
        AND to_regclass('gis_core.gis_datasets') IS NOT NULL) AS gis_core_tables_ready
\gset
\if :gis_core_tables_ready
GRANT SELECT ON gis_core.gis_layers, gis_core.gis_datasets TO :"ro_user";
\endif
GRANT SELECT ON ALL TABLES IN SCHEMA gis_data TO :"ro_user";
ALTER DEFAULT PRIVILEGES IN SCHEMA gis_data GRANT SELECT ON TABLES TO :"ro_user";
EOSQL
