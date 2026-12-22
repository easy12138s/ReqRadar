FROM python:3.12-slim

WORKDIR /app

COPY reqradar/ reqradar/
COPY services/index/ services/index/

RUN pip install --no-cache-dir --break-system-packages --default-timeout=300 \
    -i https://pypi.tuna.tsinghua.edu.cn/simple \
    fastapi uvicorn httpx "sqlalchemy[asyncio]>=2.0,<2.1" aiosqlite asyncpg psycopg2-binary pydantic prometheus-client pydantic-settings

EXPOSE 8003

CMD ["uvicorn", "services.index.app:app", "--host", "0.0.0.0", "--port", "8003"]
