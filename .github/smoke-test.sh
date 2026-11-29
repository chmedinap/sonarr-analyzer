#!/usr/bin/env bash
# Start IMAGE over plain HTTP and with SONARR_ANALYZER_TLS=self-signed, and check that the
# web app, the mobile API and the scheduler run in both. Used by CI and by the release.
set -euo pipefail
image="$1"

smoke() {
  local name="$1"
  shift
  docker run -d --name "$name" "$@" "$image" >/dev/null
  local healthy=0
  for _ in $(seq 1 30); do
    # The image's own healthcheck: web app and API, over https when TLS is on
    if docker exec "$name" python -m sonarr_analyzer.healthcheck 2>/dev/null; then
      healthy=1
      break
    fi
    sleep 2
  done
  # Exact argv, so this checker's own command line does not count; no grep -q, which
  # exits early and fails the pipe under pipefail
  if [ "$healthy" = 1 ] && docker exec "$name" sh -c \
    'for f in /proc/[0-9]*/cmdline; do tr "\0" " " < "$f"; echo; done' \
    | grep -x "python -m sonarr_analyzer.scheduler " >/dev/null; then
    echo "ok: $name"
    docker rm -f "$name" >/dev/null
  else
    echo "FAILED: $name"
    docker exec "$name" python -m sonarr_analyzer.healthcheck || true
    docker logs "$name" || true
    docker rm -f "$name" >/dev/null
    return 1
  fi
}

smoke sa-smoke-http
smoke sa-smoke-tls -e SONARR_ANALYZER_TLS=self-signed
