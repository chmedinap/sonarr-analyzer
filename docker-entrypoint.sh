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

# Run scheduled analyses in a dedicated process so they fire even when nobody has the
# web UI open. The Streamlit app then skips its own in-process scheduler thread.
# Usage: start_scheduler [command prefix, e.g. "gosu appuser"] -- "$@"
start_scheduler() {
    local prefix=()
    while [ "$1" != "--" ]; do prefix+=("$1"); shift; done
    shift
    [ "$1" = "streamlit" ] || return 0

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

    # Set proper permissions (755 for directory, 644 for files)
    chmod -R u+rwX,go+rX,go-w "$DATA_DIR" 2>/dev/null || {
        echo "⚠️  Warning: Could not set permissions on $DATA_DIR"
    }

    echo "✅ Permissions configured"
    echo "👤 Switching to appuser (UID 1000)..."

    start_scheduler gosu appuser -- "$@"

    # Drop privileges and run as appuser using gosu
    exec gosu appuser "$@"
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

    start_scheduler -- "$@"

    # Execute the main command
    exec "$@"
fi
