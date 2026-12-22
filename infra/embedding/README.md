# ReqRadar Embedding / Rerank 服务

复用 MemLake `deploy/embedding_server.py`、`embedding_remote.py`、`rerank_tokens.py`（基线 `c22b50d`）。

## 配置分层

1. **服务层**（容器环境）：`EMBEDDING_PROVIDER=local|remote`、`EMBEDDING_DEVICE=cpu|cuda`、`MODEL_PATH`、`RERANK_MODEL_PATH`、`EMBEDDING_ENCODE_BATCH_SIZE`、`EMBEDDING_MAX_SEQ_LENGTH`、`EMBEDDING_API_BASE/API_KEY/API_MODEL`（remote）。
2. **Profile 层**（`profiles.yaml` / 部署配置）：`profile_id`、model、dimension、version、prompt_name、vector_space、rerank 能力。当前单进程只加载一个模型，一个容器对应一个 profile；多 profile 通过多实例部署。
3. **业务层**：knowledge-service / ingestion 通过 `KNOWLEDGE_EMBEDDING_PROFILE`、`CODE_EMBEDDING_PROFILE` 选择 profile；不同 profile 向量空间不可混用。

## 端点

- `GET /health` → `{status, provider, model, dimension, has_rerank, profile}`
- `POST /embed`：`{texts, prompt?, prompt_name?}` → `{embeddings, dimension}`
- `POST /rerank`：`{query, texts}` → `{scores, order}`（未加载模型时 503）
- `GET /metrics`（Prometheus）

## 构建

```bash
# 轻量 remote 模式（不下载模型，适合快速验证）
docker compose build --build-arg EMBEDDING_PROVIDER=remote embedding

# local 模式（默认，镜像较大，需下载 Qwen3-Embedding-0.6B 与可选 bge-reranker-base）
docker compose build embedding
```
