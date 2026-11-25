# Sonarr Analyzer v0.4
FROM python:3.12-slim

WORKDIR /app

# All dependencies ship as wheels, so no compiler or build stage is needed
COPY requirements.txt .
RUN pip install --no-cache-dir --root-user-action=ignore -r requirements.txt

# Non-root user; the entrypoint drops to it with setpriv (part of the base image)
RUN useradd -m -u 1000 appuser && \
    mkdir -p /app/data && chown appuser:appuser /app/data

COPY --chmod=755 docker-entrypoint.sh /usr/local/bin/
COPY .streamlit /app/.streamlit
COPY app.py auth.py security.py storage.py ./

ENV PYTHONUNBUFFERED=1 \
    STREAMLIT_SERVER_PORT=8501 \
    STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    STREAMLIT_SERVER_FILE_WATCHER_TYPE=none

EXPOSE 8501
VOLUME ["/app/data"]

HEALTHCHECK --interval=30s --timeout=10s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8501/_stcore/health', timeout=5)" || exit 1

ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["streamlit", "run", "app.py"]
