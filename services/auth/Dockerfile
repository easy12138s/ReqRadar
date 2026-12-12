FROM python:3.12-slim

WORKDIR /app

COPY reqradar/ reqradar/
COPY services/auth/ services/auth/

RUN pip install --no-cache-dir --break-system-packages --default-timeout=300 \
    -i https://pypi.tuna.tsinghua.edu.cn/simple \
    fastapi uvicorn pyjwt "sqlalchemy[asyncio]>=2.0,<2.1" aiosqlite asyncpg pydantic bcrypt

EXPOSE 8001

CMD ["uvicorn", "services.auth.app:app", "--host", "0.0.0.0", "--port", "8001"]
