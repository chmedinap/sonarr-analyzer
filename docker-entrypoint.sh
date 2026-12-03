#!/bin/bash
set -e

# Sonarr Analyzer Docker Entrypoint
# Ensures proper permissions for bind mounts before starting the app

VERSION="$(python -c 'import sonarr_analyzer; print(sonarr_analyzer.__version__)' 2>/dev/null || echo unknown)"
echo "🔧 Sonarr Analyzer v${VERSION} - Starting up..."

# Data directory
DATA_DIR="/app/data"

# Ensure data directory exists
if [ ! -d "$DATA_DIR" ]; then
    echo "📁 Creating data directory: $DATA_DIR"
    mkdir -p "$DATA_DIR"
fi

# The public demo (SONARR_ANALYZER_DEMO=1) has made-up data and runs only the web app
is_demo() { [ "${SONARR_ANALYZER_DEMO:-0}" = "1" ]; }

# Demo mode: generate the example data before the web app starts. It refuses a data
# directory with real data, which stops the container. Same usage as start_scheduler.
prepare_demo() {
    local prefix=()
    while [ "$1" != "--" ]; do prefix+=("$1"); shift; done
    shift
    [ "$1" = "streamlit" ] && is_demo || return 0
    echo "🧪 Demo mode: generating example data..."
    "${prefix[@]}" python -m sonarr_analyzer.demo || exit 1
}

# Run scheduled analyses in a dedicated process so they fire even when nobody has the
# web UI open. The Streamlit app then skips its own in-process scheduler thread.
# Usage: start_scheduler [command prefix, e.g. "$DROP"] -- "$@"
start_scheduler() {
    local prefix=()
    while [ "$1" != "--" ]; do prefix+=("$1"); shift; done
    shift
    [ "$1" = "streamlit" ] || return 0
    is_demo && return 0

    export SONARR_ANALYZER_SCHEDULER=0
    echo "⏰ Starting background scheduler..."
    # The restart loop itself runs under the prefix, so nothing is left running as root
    "${prefix[@]}" bash -c '
        while true; do
            python -m sonarr_analyzer.scheduler
            echo "⚠️  Scheduler exited (code $?), restarting in 10s..."
            sleep 10
        done
    ' &
}

# Run the mobile API (port 8502) in its own process, like the scheduler.
# SONARR_ANALYZER_API=0 turns it off. Same usage as start_scheduler.
start_api() {
    local prefix=()
    while [ "$1" != "--" ]; do prefix+=("$1"); shift; done
    shift
    [ "$1" = "streamlit" ] || return 0
    if [ "${SONARR_ANALYZER_API:-1}" = "0" ] || is_demo; then
        echo "📵 Mobile API disabled (SONARR_ANALYZER_API=0 or demo mode)"
        return 0
    fi

    echo "📱 Starting mobile API on port 8502..."
    # shortcut: one worker, because the login rate limit is in memory; a shared store would allow more
    "${prefix[@]}" bash -c '
        while true; do
            uvicorn sonarr_analyzer.api:app --host 0.0.0.0 --port 8502 --proxy-headers
            echo "⚠️  Mobile API exited (code $?), restarting in 10s..."
            sleep 10
        done
    ' &
}

# HTTPS with a self-signed certificate (SONARR_ANALYZER_TLS=self-signed): create it as
# appuser on first start and point Streamlit and uvicorn at it. Same usage as start_scheduler.
setup_tls() {
    local prefix=()
    while [ "$1" != "--" ]; do prefix+=("$1"); shift; done
    shift
    [ "$1" = "streamlit" ] || return 0
    # Also validates SONARR_ANALYZER_TLS: an unknown value stops the container
    "${prefix[@]}" python -m sonarr_analyzer.tls || exit 1
    local mode
    mode="$(echo ${SONARR_ANALYZER_TLS:-none})"
    if [ "${mode,,}" = "self-signed" ]; then
        export STREAMLIT_SERVER_SSL_CERT_FILE="$DATA_DIR/tls/cert.pem"
        export STREAMLIT_SERVER_SSL_KEY_FILE="$DATA_DIR/tls/key.pem"
        export UVICORN_SSL_CERTFILE="$DATA_DIR/tls/cert.pem"
        export UVICORN_SSL_KEYFILE="$DATA_DIR/tls/key.pem"
    fi
}

# Streamlit's own banner is off (.streamlit/config.toml): it looked up the public IP
announce_web() {
    [ "$1" = "streamlit" ] || return 0
    local scheme=http
    [ -n "${STREAMLIT_SERVER_SSL_CERT_FILE:-}" ] && scheme=https
    echo "🌐 Starting web app on port ${STREAMLIT_SERVER_PORT:-8501} (${scheme})..."
}

# Check if we're running as root (UID 0)
if [ "$(id -u)" = "0" ]; then
    echo "🔐 Running as root - fixing permissions for bind mounts..."

    # Set proper ownership for data directory
    # This ensures bind mounts work correctly
    chown -R appuser:appuser "$DATA_DIR" 2>/dev/null || {
        echo "⚠️  Warning: Could not change ownership of $DATA_DIR"
        echo "    This is normal for some bind mount configurations."
        echo "    If you encounter permission errors, please run on host:"
        echo "    sudo chown -R 1000:1000 /path/to/data"
    }

    echo "✅ Permissions configured"
    echo "👤 Switching to appuser (UID 1000)..."

    # Only ownership is fixed above: a chmod would undo the 600 mode of .master.key
    export HOME=/home/appuser
    DROP=(setpriv --reuid=appuser --regid=appuser --init-groups)

    setup_tls "${DROP[@]}" -- "$@"
    prepare_demo "${DROP[@]}" -- "$@"
    start_scheduler "${DROP[@]}" -- "$@"
    start_api "${DROP[@]}" -- "$@"

    announce_web "$@"
    exec "${DROP[@]}" "$@"
else
    echo "👤 Running as appuser (UID $(id -u))"

    # Check if data directory is writable
    if [ ! -w "$DATA_DIR" ]; then
        echo "❌ ERROR: Data directory is not writable!"
        echo ""
        echo "   The container user (UID $(id -u)) cannot write to: $DATA_DIR"
        echo ""
        echo "   For bind mounts, please run on your host machine:"
        echo "   sudo chown -R $(id -u):$(id -g) /path/to/your/data/directory"
        echo ""
        echo "   Or use a named volume instead:"
        echo "   docker run -v sonarr-data:/app/data ..."
        echo ""
        exit 1
    fi

    echo "✅ Data directory is writable"

    setup_tls -- "$@"
    prepare_demo -- "$@"
    start_scheduler -- "$@"
    start_api -- "$@"

    # Execute the main command
    announce_web "$@"
    exec "$@"
fi
