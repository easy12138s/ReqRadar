FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir \
    -i https://pypi.tuna.tsinghua.edu.cn/simple \
    fastapi \
    httpx \
    pydantic \
    pytest \
    pytest-asyncio \
    uvicorn \
    "sqlalchemy[asyncio]>=2.0,<2.1" \
    aiosqlite \
    asyncpg \
    psycopg2-binary \
    alembic \
    redis \
    pyjwt \
    bcrypt \
    pyyaml \
    fastmcp \
    jinja2 \
    python-multipart \
    cryptography

COPY tests /app/tests

ENV PYTHONPATH=/app
ENV PYTHONDONTWRITEBYTECODE=1
