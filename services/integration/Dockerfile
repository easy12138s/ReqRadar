FROM python:3.12-slim

WORKDIR /app

COPY reqradar/kernel/ reqradar/kernel/
COPY reqradar/infrastructure/ reqradar/infrastructure/
COPY reqradar/knowledge_svc/ reqradar/knowledge_svc/
COPY reqradar/ingestion/ reqradar/ingestion/
COPY reqradar/cognitive_rt/ reqradar/cognitive_rt/
COPY services/integration/ services/integration/

RUN pip install --no-cache-dir --break-system-packages --default-timeout=300 \
    -i https://pypi.tuna.tsinghua.edu.cn/simple \
    fastapi uvicorn httpx fastmcp "sqlalchemy[asyncio]>=2.0,<2.1" aiosqlite asyncpg psycopg2-binary pydantic pydantic-settings prometheus-client "bcrypt>=4.0"

EXPOSE 8005

CMD ["uvicorn", "services.integration.app:app", "--host", "0.0.0.0", "--port", "8005"]
