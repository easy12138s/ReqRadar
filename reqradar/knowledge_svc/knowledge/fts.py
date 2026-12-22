"""全文检索（zhparser）触发器 SQL 生成与一致性校验。

触发器 `knowledge_tsv_trigger` 的 CASE 分支由注册表 `NODE_TYPE_DEFS[*].fts_fields`
生成，避免新增节点类型遗漏全文属性文本。迁移中固化生成的 SQL；健康检查会校验
注册表类型与触发器定义覆盖一致。
"""

from __future__ import annotations

from reqradar.knowledge_svc.knowledge.registry import NODE_TYPE_DEFS

FTS_CONFIG = "public.chinese"
TRIGGER_FUNCTION = "knowledge_tsv_trigger"
TRIGGER_NAME = "trg_knowledge_node_tsv"


def build_trigger_function_sql() -> str:
    branches: list[str] = []
    for name, defn in NODE_TYPE_DEFS.items():
        if not defn.fts_fields:
            continue
        fields = ", ".join(f"NEW.properties->>'{field}'" for field in defn.fts_fields)
        branches.append(
            f"WHEN '{name}' THEN\n                props_text := concat_ws(' ', {fields});"
        )
    case_sql = "\n                    ".join(branches)
    return f"""
CREATE OR REPLACE FUNCTION knowledge.{TRIGGER_FUNCTION}() RETURNS trigger AS $$
DECLARE
    props_text text := '';
BEGIN
    CASE NEW.type
        {case_sql}
        ELSE
            props_text := '';
    END CASE;
    NEW.content_tsv := to_tsvector('{FTS_CONFIG}', coalesce(NEW.title, ''))
        || to_tsvector('{FTS_CONFIG}', coalesce(NEW.content, ''))
        || to_tsvector('{FTS_CONFIG}', props_text);
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
""".strip()


def build_create_trigger_sql() -> str:
    return (
        f"DROP TRIGGER IF EXISTS {TRIGGER_NAME} ON knowledge.knowledge_node; "
        f"CREATE TRIGGER {TRIGGER_NAME} BEFORE INSERT OR UPDATE ON knowledge.knowledge_node "
        f"FOR EACH ROW EXECUTE FUNCTION knowledge.{TRIGGER_FUNCTION}()"
    )
