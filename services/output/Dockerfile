FROM python:3.12-slim

WORKDIR /app

COPY reqradar/ reqradar/
COPY services/output/ services/output/

RUN pip install --no-cache-dir --break-system-packages --default-timeout=300 \
    -i https://pypi.tuna.tsinghua.edu.cn/simple \
    fastapi uvicorn httpx jinja2 pydantic pyyaml "sqlalchemy[asyncio]>=2.0,<2.1" aiosqlite psycopg2-binary asyncpg cryptography

EXPOSE 8004

CMD ["uvicorn", "services.output.app:app", "--host", "0.0.0.0", "--port", "8004"]
