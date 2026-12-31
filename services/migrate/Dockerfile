FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml README.md alembic.ini ./
COPY alembic/ alembic/
COPY services/knowledge/alembic.ini services/knowledge/alembic.ini
COPY services/knowledge/alembic/ services/knowledge/alembic/
COPY scripts/migrate.py scripts/migrate.py
COPY reqradar/ reqradar/

RUN pip install --no-cache-dir --break-system-packages --default-timeout=300 \
    -i https://pypi.tuna.tsinghua.edu.cn/simple \
    alembic "sqlalchemy>=2.0,<2.1" "psycopg[binary]>=3.2" asyncpg aiosqlite \
    pydantic pydantic-settings pgvector greenlet httpx prometheus-client cryptography

ENTRYPOINT ["python", "scripts/migrate.py"]
