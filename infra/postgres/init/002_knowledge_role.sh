#!/usr/bin/env bash
# 创建 knowledge-service 运行时最小权限角色（数据库 owner 保留给迁移/管理使用）。
# 仅在数据目录首次初始化时执行；通过 POSTGRES_* 环境变量连接。
set -euo pipefail

if [ -z "${KNOWLEDGE_DB_USER:-}" ] || [ -z "${KNOWLEDGE_DB_PASSWORD:-}" ]; then
  echo "postgres-init: KNOWLEDGE_DB_USER/KNOWLEDGE_DB_PASSWORD 未设置，跳过 knowledge 运行时角色创建"
  exit 0
fi

echo "postgres-init: creating/updating runtime role '${KNOWLEDGE_DB_USER}' with least privilege"

psql -v ON_ERROR_STOP=1 \
  --username "${POSTGRES_USER}" \
  --dbname "${POSTGRES_DB}" \
  --set=knowledge_user="${KNOWLEDGE_DB_USER}" \
  --set=knowledge_pass="${KNOWLEDGE_DB_PASSWORD}" <<'EOSQL'
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'knowledge_user', :'knowledge_pass')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'knowledge_user')
\gexec

SELECT format('ALTER ROLE %I WITH LOGIN PASSWORD %L', :'knowledge_user', :'knowledge_pass')
\gexec

-- 只允许在 knowledge schema 内做 DML，不允许 DDL（运行时无 CREATE）
GRANT USAGE ON SCHEMA knowledge TO :"knowledge_user";
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA knowledge TO :"knowledge_user";
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA knowledge TO :"knowledge_user";

ALTER DEFAULT PRIVILEGES IN SCHEMA knowledge
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO :"knowledge_user";
ALTER DEFAULT PRIVILEGES IN SCHEMA knowledge
    GRANT USAGE, SELECT ON SEQUENCES TO :"knowledge_user";

-- AGE graph 访问（ag_catalog）与中文 FTS 配置解析所需的最小权限
GRANT USAGE ON SCHEMA ag_catalog TO :"knowledge_user";
GRANT SELECT ON ALL TABLES IN SCHEMA ag_catalog TO :"knowledge_user";
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA ag_catalog TO :"knowledge_user";
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA ag_catalog TO :"knowledge_user";
GRANT USAGE ON SCHEMA public TO :"knowledge_user";

-- AGE 在创建节点/关系 label 时要求对图 schema 及基础 label 表拥有 owner 权限，
-- 因此将 graph schema（reqradar_knowledge）及其基础 label 表交给运行时角色；
-- 运行时角色仍不拥有 public/knowledge schema 的 DDL 权限。
ALTER SCHEMA reqradar_knowledge OWNER TO :"knowledge_user";
ALTER TABLE reqradar_knowledge._ag_label_vertex OWNER TO :"knowledge_user";
ALTER TABLE reqradar_knowledge._ag_label_edge OWNER TO :"knowledge_user";
ALTER SEQUENCE reqradar_knowledge._label_id_seq OWNER TO :"knowledge_user";

-- LOAD 'age' 仅 superuser 可执行；通过角色级 session_preload_libraries 在连接时加载 AGE，
-- knowledge-service 的 AGE 适配代码不再显式执行 LOAD（P1 适配项）。
ALTER ROLE :"knowledge_user" SET session_preload_libraries = 'age';
EOSQL
