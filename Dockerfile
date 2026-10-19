# Sonarr Analyzer
# Multi-stage build for optimized image size

ARG PYTHON_IMAGE=python:3.12-slim-trixie

FROM ${PYTHON_IMAGE} AS builder

# Set working directory
WORKDIR /app

# Copy requirements and install Python dependencies.
# Every dependency ships wheels for amd64 and arm64, so no compiler is needed;
# --only-binary makes a missing wheel fail the build instead of compiling silently.
COPY requirements.txt .
RUN pip install --no-cache-dir --user --only-binary=:all: -r requirements.txt


# Production stage
FROM ${PYTHON_IMAGE}

# Set working directory
WORKDIR /app

# Install gosu for secure privilege dropping (Debian compatible)
# gosu is the standard tool for dropping privileges in Debian-based images
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        ca-certificates \
        gnupg \
        wget \
    ; \
    rm -rf /var/lib/apt/lists/*; \
    \
    # Install gosu from official GitHub releases
    dpkgArch="$(dpkg --print-architecture | awk -F- '{ print $NF }')"; \
    wget -O /usr/local/bin/gosu "https://github.com/tianon/gosu/releases/download/1.17/gosu-$dpkgArch"; \
    wget -O /usr/local/bin/gosu.asc "https://github.com/tianon/gosu/releases/download/1.17/gosu-$dpkgArch.asc"; \
    \
    # Verify gosu signature (security best practice)
    export GNUPGHOME="$(mktemp -d)"; \
    gpg --batch --keyserver hkps://keys.openpgp.org --recv-keys B42F6819007F00F88E364FD4036A9C25BF357DD4; \
    gpg --batch --verify /usr/local/bin/gosu.asc /usr/local/bin/gosu; \
    gpgconf --kill all; \
    rm -rf "$GNUPGHOME" /usr/local/bin/gosu.asc; \
    \
    # Make gosu executable
    chmod +x /usr/local/bin/gosu; \
    # Verify gosu works
    gosu --version; \
    gosu nobody true; \
    \
    # Clean up build dependencies to keep image slim
    apt-get purge -y --auto-remove \
        ca-certificates \
        gnupg \
        wget \
    ; \
    rm -rf /var/lib/apt/lists/*

# Create non-root user for security
RUN useradd -m -u 1000 appuser && \
    chown -R appuser:appuser /app

# Copy Python dependencies from builder
COPY --from=builder /root/.local /home/appuser/.local

# Copy entrypoint script
COPY docker-entrypoint.sh /usr/local/bin/
RUN chmod +x /usr/local/bin/docker-entrypoint.sh

# Copy application code
COPY app.py .
COPY sonarr_analyzer ./sonarr_analyzer

# Copy Streamlit configuration (CORS and XSRF protection stay at Streamlit's secure defaults)
COPY .streamlit /home/appuser/.streamlit
RUN chown -R appuser:appuser /home/appuser/.streamlit

# Create data directory for persistent storage
RUN mkdir -p /app/data && chown -R appuser:appuser /app/data

# Set environment variables
ENV PATH=/home/appuser/.local/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    STREAMLIT_SERVER_PORT=8501 \
    STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    STREAMLIT_SERVER_FILE_WATCHER_TYPE=none

# Expose Streamlit port
EXPOSE 8501

# Volume for persistent data
VOLUME ["/app/data"]

# Health check using Python (no extra packages needed)
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8501/_stcore/health', timeout=5)" || exit 1

# Use entrypoint to handle permissions and drop privileges
ENTRYPOINT ["docker-entrypoint.sh"]

# Run the application (will be executed by entrypoint as appuser)
CMD ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0"]
