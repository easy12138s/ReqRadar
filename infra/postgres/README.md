# ReqRadar PostgreSQL 17 基础镜像

P0-A 兼容性验证用镜像，基于 `postgres:17` 并编译安装：

- Apache AGE `PG17/v1.7.0-rc0`
- pgvector `v0.8.6`
- scws + zhparser（中文全文检索）

初始化脚本 `init/001_extensions.sql` 负责创建扩展、`chinese` 文本检索配置、AGE graph `reqradar_knowledge` 和 `knowledge` schema；`init/002_knowledge_role.sh` 创建 knowledge-service 运行时最小权限角色（由 Compose 的 `KNOWLEDGE_DB_USER/KNOWLEDGE_DB_PASSWORD` 控制，仅首次初始化 data volume 时执行）。

## 可配置构建参数

通过 `.env` 或 compose build args 覆盖，不写死镜像源：

| 参数 | 默认 | 说明 |
|---|---|---|
| `APT_MIRROR` | 空（官方源） | Debian 镜像源主机（需确认该镜像同步了 trixie 仓库，如 `mirrors.tuna.tsinghua.edu.cn`；官方源偶发 500 时可切换） |
| `GITHUB_MIRROR` | 空（官方 GitHub） | 加速前缀，如 `https://ghfast.top/` |
| `AGE_VERSION` | `PG17/v1.7.0-rc0` | Apache AGE 分支/标签 |
| `PGVECTOR_VERSION` | `v0.8.6` | pgvector 标签 |

## 启动与验证

```bash
# 构建（镜像源可按需传参）
docker compose build postgres-test

# 启动测试库（profile=test，仅绑定 127.0.0.1:5433）
docker compose --profile test up -d postgres-test

# 运行 P0-A 验证（需要可用的 Python 3.12 + alembic + sqlalchemy + asyncpg）
python scripts/p0a_verify.py --keep
```

注意：

- 数据库初始化只在新 volume 首次启动时执行；修改 `init/` 或角色密码后需要重建 volume 才能重新初始化；
- AGE graph 是数据库级对象，不是普通 schema；备份/恢复/权限需要单独验证；
- `knowledge_runtime` 为最小权限运行时角色（无 DDL）；迁移使用数据库 owner 角色。
