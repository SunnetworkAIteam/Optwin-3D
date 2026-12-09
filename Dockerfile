FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOST=0.0.0.0 PORT=8000 BOARD_STORE=/data/store BACKUP_DIR=/data/backups
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libspatialindex-dev libglib2.0-0 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN grep -v "^embreex" requirements.txt > /tmp/req.txt && pip install --no-cache-dir -r /tmp/req.txt \
    && (pip install --no-cache-dir embreex || echo "embreex not available here: using rtree (slower 3D scans)")
COPY . .
RUN useradd -m app && mkdir -p /data/store /data/backups && chown -R app /data /app
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD python -c "import urllib.request;urllib.request.urlopen('http://localhost:8000/readyz')" || exit 1
CMD ["python", "app/server.py"]
