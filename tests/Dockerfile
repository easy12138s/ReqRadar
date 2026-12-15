FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir \
    -i https://pypi.tuna.tsinghua.edu.cn/simple \
    fastapi \
    httpx \
    pydantic \
    pytest \
    uvicorn

COPY tests /app/tests

ENV PYTHONPATH=/app
ENV PYTHONDONTWRITEBYTECODE=1
