FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8000

WORKDIR /app

# 依赖层单独缓存
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 应用代码
COPY backend/ ./backend/

# 数据目录（SQLite 持久化，挂卷到此路径）
RUN mkdir -p /app/data && \
    adduser --disabled-password --gecos "" --uid 10001 muse && \
    chown -R muse:muse /app
USER muse

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,os,sys; \
u='http://127.0.0.1:'+os.environ.get('PORT','8000')+'/api/health'; \
sys.exit(0 if urllib.request.urlopen(u,timeout=8).status==200 else 1)"

CMD ["sh", "-c", "python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --app-dir backend"]
