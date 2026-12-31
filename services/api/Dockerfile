FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

COPY reqradar/ reqradar/
COPY services/api/ services/api/

RUN pip install --no-cache-dir --break-system-packages --default-timeout=300 \
    -i https://pypi.tuna.tsinghua.edu.cn/simple \
    fastapi uvicorn[standard] httpx pyjwt "sqlalchemy[asyncio]>=2.0,<2.1" aiosqlite asyncpg redis pydantic pydantic-settings python-multipart prometheus-client cryptography

EXPOSE 8000

CMD ["uvicorn", "services.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
