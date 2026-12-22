FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml README.md ./
COPY reqradar/ reqradar/
COPY services/ services/

RUN pip install --no-cache-dir --break-system-packages --default-timeout=300 \
    -i https://pypi.tuna.tsinghua.edu.cn/simple .

EXPOSE 8006

CMD ["python", "-m", "services.knowledge.server"]
