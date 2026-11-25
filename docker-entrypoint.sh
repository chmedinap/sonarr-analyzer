#!/bin/bash
set -e

# Sonarr Analyzer Docker Entrypoint
# Fixes ownership of bind mounts, then runs the app as appuser (UID 1000).

echo "🔧 Sonarr Analyzer v0.4 - Starting up..."

DATA_DIR="/app/data"
mkdir -p "$DATA_DIR"

if [ "$(id -u)" = "0" ]; then
    # Only ownership is changed: a chmod here would undo the 600 mode of .master.key
    chown -R appuser:appuser "$DATA_DIR" 2>/dev/null || {
        echo "⚠️  Warning: Could not change ownership of $DATA_DIR"
        echo "    If you encounter permission errors, run on the host:"
        echo "    sudo chown -R 1000:1000 /path/to/data"
    }
    echo "👤 Switching to appuser (UID 1000)..."
    export HOME=/home/appuser
    exec setpriv --reuid=appuser --regid=appuser --init-groups "$@"
fi

echo "👤 Running as UID $(id -u)"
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

exec "$@"
