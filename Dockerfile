# Sonarr Analyzer
ARG PYTHON_IMAGE=python:3.12-slim-trixie
FROM ${PYTHON_IMAGE}

WORKDIR /app

# Every dependency ships wheels for amd64 and arm64, so no compiler or build stage is needed;
# --only-binary makes a missing wheel fail the build instead of compiling silently.
COPY requirements.txt .
RUN pip install --no-cache-dir --root-user-action=ignore --only-binary=:all: -r requirements.txt

# Non-root user; the entrypoint drops to it with setpriv (util-linux, part of the base image)
RUN useradd -m -u 1000 appuser && \
    mkdir -p /app/data && chown appuser:appuser /app/data

COPY --chmod=755 docker-entrypoint.sh /usr/local/bin/
# Streamlit reads .streamlit/config.toml from the working directory
# (CORS and XSRF protection stay at Streamlit's secure defaults)
COPY .streamlit /app/.streamlit
COPY app.py .
COPY sonarr_analyzer ./sonarr_analyzer

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    STREAMLIT_SERVER_PORT=8501 \
    STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    STREAMLIT_SERVER_FILE_WATCHER_TYPE=none

# 8501: web app · 8502: mobile API
EXPOSE 8501 8502
VOLUME ["/app/data"]

HEALTHCHECK --interval=30s --timeout=10s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8501/_stcore/health', timeout=5)" || exit 1

ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["streamlit", "run", "app.py"]
