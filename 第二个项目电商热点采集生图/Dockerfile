FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Shanghai \
    OUTPUT_DIR=/app/output \
    WEB_PORT=8787 \
    HOTSHOT_DB=sqlite:////data/hotshot.db

WORKDIR /app

# 依赖层单独缓存
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt opencv-python-headless

COPY hotshot ./hotshot
COPY web ./web
COPY data ./data

# 相对路径都落在 /app 下：产物目录 / 品类趋势 / SQLite 库分别挂出来
VOLUME ["/app/output", "/app/data", "/data"]
EXPOSE 8787

CMD ["python", "-X", "utf8", "-m", "hotshot.api"]
