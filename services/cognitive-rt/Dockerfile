FROM python:3.12-slim

WORKDIR /app

COPY reqradar/ reqradar/

RUN pip install --no-cache-dir --break-system-packages --default-timeout=300 \
    -i https://pypi.tuna.tsinghua.edu.cn/simple \
    fastapi uvicorn httpx pyjwt "sqlalchemy[asyncio]>=2.0,<2.1" aiosqlite asyncpg psycopg2-binary redis pydantic pydantic-settings pyyaml prometheus-client cryptography

EXPOSE 8002

CMD ["uvicorn", "reqradar.cognitive_rt.runtime.server:app", "--host", "0.0.0.0", "--port", "8002"]
