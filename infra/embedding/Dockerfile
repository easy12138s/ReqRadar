# ReqRadar Embedding / Rerank 服务镜像
# 复用 MemLake deploy/Dockerfile.embedding 方案（基线 c22b50d）。
#
# 两种模式（EMBEDDING_PROVIDER）：
#   local（默认）：sentence-transformers + Qwen3-Embedding-0.6B + 可选 bge-reranker-base
#   remote：不安装 torch/模型，转发 OpenAI 兼容 embedding API
#
# 构建参数：
#   TORCH_CUDA=false|cuda 推理设备构建类型
#   EMBEDDING_PROVIDER=local|remote
#   DOWNLOAD_MODEL=true|false
#   DOWNLOAD_RERANK_MODEL=true|false
#   PIP_INDEX_URL=https://pypi.org/simple（可配置镜像源）

FROM python:3.11-slim

ARG TORCH_CUDA=false
ARG EMBEDDING_PROVIDER=local
ARG DOWNLOAD_MODEL=true
ARG DOWNLOAD_RERANK_MODEL=true
ARG PIP_INDEX_URL=https://pypi.org/simple

RUN pip config set global.index-url "${PIP_INDEX_URL}"

RUN if [ "$EMBEDDING_PROVIDER" = "remote" ]; then \
        pip install --no-cache-dir \
        fastapi>=0.115.0 \
        uvicorn[standard]>=0.30.0 \
        httpx>=0.27.0 \
        numpy>=1.26.0; \
    elif [ "$TORCH_CUDA" = "true" ]; then \
        pip install --no-cache-dir \
        sentence-transformers==6.0.0 \
        transformers==5.15.1 \
        fastapi>=0.115.0 \
        uvicorn[standard]>=0.30.0 \
        modelscope; \
    else \
        pip install --no-cache-dir --timeout 120 --retries 10 --no-deps "torch>=2.2" \
            --index-url https://download.pytorch.org/whl/cpu \
        && pip install --no-cache-dir --timeout 120 --retries 10 \
            --index-url "${PIP_INDEX_URL}" \
            sentence-transformers==6.0.0 \
            transformers==5.15.1 \
            fastapi>=0.115.0 \
            uvicorn[standard]>=0.30.0 \
            modelscope; \
    fi

RUN if [ "$EMBEDDING_PROVIDER" != "remote" ] && [ "$DOWNLOAD_MODEL" = "true" ]; then \
      python -c "from modelscope import snapshot_download; snapshot_download('Qwen/Qwen3-Embedding-0.6B', cache_dir='/models')" \
      && ln -s /models/models/Qwen--Qwen3-Embedding-0.6B/snapshots/master /models/Qwen3-Embedding-0.6B \
      && rm -f /models/Qwen3-Embedding-0.6B/pytorch_model.bin; \
    fi

RUN if [ "$EMBEDDING_PROVIDER" != "remote" ] && [ "$DOWNLOAD_RERANK_MODEL" = "true" ]; then \
      python -c "from modelscope import snapshot_download; snapshot_download('BAAI/bge-reranker-base', cache_dir='/models')" \
      && ln -s /models/models/BAAI--bge-reranker-base/snapshots/master /models/bge-reranker-base \
      && rm -f /models/models/BAAI--bge-reranker-base/snapshots/master/pytorch_model.bin \
      && rm -rf /models/models/BAAI--bge-reranker-base/snapshots/master/onnx; \
    fi

WORKDIR /app
COPY embedding_server.py /app/
COPY embedding_remote.py /app/
COPY rerank_tokens.py /app/

RUN pip install --no-cache-dir "prometheus-client>=0.20.0" "structlog>=24.1.0"

ENV MODEL_PATH=/models/Qwen3-Embedding-0.6B
ENV RERANK_MODEL_PATH=/models/bge-reranker-base
ENV EMBEDDING_PROVIDER=${EMBEDDING_PROVIDER}
ENV EMBEDDING_PROFILE=knowledge_default

EXPOSE 8001
CMD ["uvicorn", "embedding_server:app", "--host", "0.0.0.0", "--port", "8001", "--no-access-log", "--log-level", "warning"]
