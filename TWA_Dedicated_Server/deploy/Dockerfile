FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TWA_DB_PATH=/app/persist/arena.db \
    TWA_LOG_DIR=/app/persist

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY server /app/server
RUN mkdir -p /app/persist /app/server/mods

EXPOSE 8000/tcp 5222/tcp 55563/udp 55564/tcp 55565/udp 55566/udp

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthcheck', timeout=3)" || exit 1

CMD ["python", "server/run_server.py"]
