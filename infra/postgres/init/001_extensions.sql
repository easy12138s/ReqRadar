-- ReqRadar PostgreSQL 初始化脚本
-- 仅在数据目录首次初始化时由官方 postgres 镜像自动执行。

CREATE EXTENSION IF NOT EXISTS age;
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS zhparser;

-- 中文全文检索配置（幂等创建）
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_ts_config WHERE cfgname = 'chinese') THEN
        CREATE TEXT SEARCH CONFIGURATION chinese (PARSER = zhparser);
        ALTER TEXT SEARCH CONFIGURATION chinese ADD MAPPING FOR n,v,a,i,e,l WITH simple;
    END IF;
END
$$;

-- AGE graph（数据库级对象；与普通 schema 不同，需单独验证/授权/备份）
LOAD 'age';
SET search_path = ag_catalog, "$user", public;
SELECT create_graph('reqradar_knowledge');

-- Long-term knowledge domain schema
CREATE SCHEMA IF NOT EXISTS knowledge;
