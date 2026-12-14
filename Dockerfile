# 《全境封鎖 2》特工數據稽核系統 (SHD-Audit) Dockerfile
FROM python:3.12-slim

WORKDIR /app

# 安裝系統基本依賴
RUN apt-get update && apt-get install -y --no-install-recommends \
    sqlite3 \
    && rm -rf /var/lib/apt/lists/*

# 複製依賴檔案並安裝 Python 套件
COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.txt

# 複製專案原始碼、設定與靜態檔案
COPY src/ ./src/
COPY web/ ./web/
COPY config/ ./config/
COPY data/division2_zh_tw.json data/meta_loot.json ./data/
COPY core/ ./core/
COPY tests/ ./tests/
COPY pytest.ini ./

# 建立資料與快取持久化目錄
VOLUME [ "/app/data" ]
ENV CACHE_DB_PATH=/app/data/shd_cache.db

EXPOSE 8000

# 預設啟動 Web 服務 (可透過 docker run 參數改為啟動 Discord Bot)
CMD ["uvicorn", "web.app:app", "--host", "0.0.0.0", "--port", "8000"]
