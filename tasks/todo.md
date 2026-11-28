# Tasks: API para apps móviles (servidor v0.7.0)

Plan: [tasks/plan.md](plan.md) · Spec: [spec/SPEC-mobile-api.md](../spec/SPEC-mobile-api.md)

Definition of Done de cada tarea (además de su Acceptance):
- `pytest -q` en verde, sin aserciones de tests existentes modificadas, y `pre-commit run --all-files` limpio.
- Probado en ejecución (curl, navegador o Docker), no solo con tests. Los caminos de error también.
- Lo que recibe input no confiable (tokens, códigos, nombres de instancia, ids) se valida y cada consulta filtra por `user_id`.
- Los eventos de auth se loguean con `logger.info`/`warning` (login de API ok/fallido, token creado o revocado, 429), **nunca** con el token, el código ni la contraseña.
- Nada fuera del alcance de la tarea y la casilla marcada aquí.

## Phase 1: Foundation

- [x] **Task 1: Mover la selección del Dashboard a `dashboard.py`** (M)
  - Qué: `candidates`, `outliers` (con `kind`/`why`) y `changes` como funciones sin Streamlit que devuelven filas con datos crudos. `candidates_table`, `outliers_table` y `changes_table` las llaman y solo formatean.
  - Acceptance:
    - `sonarr_analyzer/dashboard.py` no importa `streamlit`, ni directa ni indirectamente (`fmt_size` del `why` se mueve o se duplica en el módulo).
    - Para los mismos DataFrames, las tablas de la web son idénticas a las de antes (filas, orden, textos).
  - Verify: escribir primero `tests/test_dashboard.py` con los resultados actuales y comprobar que sigue en verde tras mover el código; `pytest tests/test_app.py tests/test_dashboard.py`.
  - Files: `sonarr_analyzer/dashboard.py`, `sonarr_analyzer/ui/library.py`, `tests/test_dashboard.py`
  - Deps: —

- [x] **Task 2: Dependencias y esqueleto de la API con `/health`** (S)
  - Qué: fijar `fastapi`, `uvicorn` y `segno` en `requirements.txt` y `httpx` en `requirements-dev.txt`. `api.py` con `openapi_url="/api/v1/openapi.json"`, docs desactivadas y `GET /api/v1/health` → `{server_version, api_version: 1, tls}`.
  - Acceptance:
    - `pip install -r requirements-dev.txt && pip check` limpio, con Streamlit 1.67 intacto.
    - `/health` responde según el contrato y `/api/v1/openapi.json` existe.
  - Verify: `pytest tests/test_api.py`; `uvicorn sonarr_analyzer.api:app --port 8502` + `curl localhost:8502/api/v1/health`.
  - Files: `requirements.txt`, `requirements-dev.txt`, `sonarr_analyzer/api.py`, `tests/test_api.py`
  - Deps: —

- [x] **Task 3: Proceso API en Docker** (S)
  - Qué: `start_api` en `docker-entrypoint.sh` (restart loop + `setpriv`, `--proxy-headers`); `EXPOSE 8502`; puerto en `docker-compose.yml`.
  - Acceptance:
    - El contenedor arranca web, scheduler y API como appuser.
    - Con `SONARR_ANALYZER_API=0` no arranca la API.
    - La imagen construye para amd64 y arm64.
  - Verify: `docker build -t sa:dev . && docker run --rm -p 8501:8501 -p 8502:8502 sa:dev` + `curl localhost:8502/api/v1/health`; `docker exec … ps -o user,cmd`; `docker buildx build --platform linux/arm64 .`.
  - Spike de riesgo (unos 15 min, sin commit): arrancar Streamlit con `STREAMLIT_SERVER_SSL_CERT_FILE`/`KEY_FILE` y un cert de `openssl req -x509`, y comprobar en el navegador que el login funciona por `wss`. Si falla, se replantea la tarea 10 **antes** de la fase 2.
  - Resultado (2026-11-27): HTTPS 200, HTTP plano rechazado y handshake `wss://…/_stcore/stream` OK (probado con `websockets`, sin navegador). La tarea 10 sigue igual. `config.api_enabled()` pasa a la tarea 10, que es la primera que lo usa en Python (aquí el entrypoint lee `SONARR_ANALYZER_API` en bash).
  - Files: `docker-entrypoint.sh`, `Dockerfile`, `docker-compose.yml`
  - Deps: 2

### Checkpoint: Foundation
- [x] Suite completa en verde; la web se ve igual (revisión manual del Dashboard)
- [x] `/health` responde dentro de Docker
- [x] Revisión con el humano (aprobado 2026-11-27)

## Phase 2: Auth slice

- [x] **Task 4: Tokens por dispositivo en `UserManager`** (M)
  - Qué: `_migration_4_api_tokens` (`api_tokens` + `pairing_codes`); `create_api_token`, `user_for_token` (con `last_used_at` como mucho cada 5 min), `list_api_tokens`, `revoke_api_token`. `update_password` revoca todos los tokens; `delete_user` borra tokens y códigos.
  - Acceptance:
    - Un `users.db` v0.6 migra y sus usuarios siguen entrando; v0.6 sigue arrancando sobre la base migrada (rollback).
    - Solo se guarda el sha256 del token, y un usuario no puede listar ni revocar tokens de otro.
    - `user_for_token` devuelve `None` para un usuario inactivo o borrado, y tras un cambio de contraseña.
  - Verify: `pytest tests/test_auth.py tests/test_migrations.py`
  - Files: `sonarr_analyzer/auth.py`, `tests/test_auth.py`, `tests/test_migrations.py`
  - Deps: —

- [x] **Task 5: `POST/DELETE /auth/token`, `/me` y rate limit** (S)
  - Qué: dependencia `current_user` (Bearer), login → 201 `{token, user}`, revocar el token actual → 204, `/me`. Rate limit en memoria: 10 fallos en 10 min por IP → 429.
  - Acceptance:
    - Credenciales malas → 401 y el lockout por cuenta sigue funcionando.
    - El fallo número 11 desde la misma IP → 429.
    - Un token revocado → 401; un token en query string se ignora.
  - Verify: `pytest tests/test_api.py`
  - Files: `sonarr_analyzer/api.py`, `tests/test_api.py`
  - Deps: 2, 4

- [x] **Task 6: "Mobile devices" en My Profile (lista y revocar)** (S)
  - Qué: tabla con nombre, alta y último uso, y un botón "Revoke" por fila.
  - Acceptance: revocar en la web hace que ese token reciba 401 en el siguiente request; el resto de My Profile no cambia.
  - Verify: `pytest tests/test_app.py` (test nuevo: listar y revocar); prueba manual con `curl` + navegador.
  - Files: `sonarr_analyzer/ui/pages/profile.py`, `tests/test_app.py`
  - Deps: 4

### Checkpoint: Auth
- [x] `curl` login → token → `/me` 200 → revocar en la web → `/me` 401
- [x] Cambiar la contraseña invalida todos los tokens
- [ ] Revisión con el humano

## Phase 3: Read slice (desbloquea iOS y Android)

- [x] **Task 7: `/instances` y `/instances/{name}/dashboard`** (M)
  - Qué: serializador común (NaN → `null`, fechas ISO 8601 con offset del `TZ`), payload del Dashboard desde `load_overview` + `dashboard.py` (top 5, `runway.status`, `forecast.projection`), 404 para instancias ajenas o inexistentes. Se generan `tests/fixtures/api/{health,instances,dashboard,dashboard_empty}.json`.
  - Acceptance:
    - Las claves y los tipos coinciden con el contrato del spec.
    - Los números y el orden son iguales a los de la web con los mismos datos sembrados.
    - El usuario B recibe 404 en las instancias de A.
  - Verify: `pytest tests/test_api.py`; `TZ=America/New_York pytest tests/test_api.py -k dates`
  - Files: `sonarr_analyzer/api.py`, `sonarr_analyzer/dashboard.py`, `tests/test_api.py`, `tests/fixtures/api/*.json`
  - Deps: 1, 5

- [x] **Task 8: Detalle de serie (`/instances/{name}/series/{series_id}`)** (S)
  - Qué: el endpoint en `api.py`, junto al resto de los payloads (última fila + `get_time_series`). Test que llama a **todos** los endpoints y comprueba que la respuesta no contiene `NaN`, `sonarr_url`, `api_token` ni `token_hash`. Se genera el fixture `series.json`.
  - Acceptance: 404 para series o instancias ajenas; el barrido no encuentra ningún secreto.
  - Verify: `pytest tests/test_api.py`
  - Files: `sonarr_analyzer/api.py`, `tests/test_api.py`, `tests/fixtures/api/series.json`, `spec/SPEC-mobile-api.md`
  - Deps: 7

### Checkpoint: Read
- [x] Criterios de éxito 5, 6 y 10 del spec cumplidos
- [x] Fixtures listos para copiar a `sonarr-analyzer-ios` y `sonarr-analyzer-and`
- [ ] Revisión con el humano: **aquí pueden arrancar las apps**

## Phase 4: TLS

- [x] **Task 9: `tls.py` (cert autofirmado y huella)** (S)
  - Qué: `config.tls_mode()` y `tls_hostnames()`; `ensure_self_signed` (EC P-256, 10 años, SAN con localhost, el hostname y `SONARR_ANALYZER_TLS_HOSTNAMES`, clave 0600); `fingerprint`; `python -m sonarr_analyzer.tls` imprime la huella.
  - Acceptance:
    - El cert se genera una sola vez y la segunda ejecución no lo cambia.
    - La clave queda con modo 0600.
    - La huella es igual a la de `openssl x509 -noout -fingerprint -sha256` (sin `:`, en minúscula).
  - Verify: `pytest tests/test_tls.py`
  - Files: `sonarr_analyzer/tls.py`, `sonarr_analyzer/config.py`, `tests/test_tls.py`
  - Deps: —

- [x] **Task 10: TLS en el entrypoint y healthcheck nuevo** (M)
  - Qué: con `SONARR_ANALYZER_TLS=self-signed`, el entrypoint genera el cert como appuser y exporta `STREAMLIT_SERVER_SSL_*` y los flags `--ssl-*` de uvicorn. `healthcheck.py` (http/https según el modo, sin verificar el cert, 8501 y 8502 si la API está activa) reemplaza el one-liner en `Dockerfile` y `docker-compose.yml`. `/health` informa `tls`. `config.api_enabled()` (movido desde la tarea 3).
  - Acceptance:
    - Con TLS, la web y la API responden por HTTPS con el mismo cert y el contenedor queda "healthy".
    - Sin TLS, el comportamiento es el de v0.6 más la API por HTTP.
    - La huella de los logs es igual a la de `openssl s_client`.
  - Verify: `pytest tests/test_tls.py`; `docker run -e SONARR_ANALYZER_TLS=self-signed …`, `docker inspect --format '{{.State.Health.Status}}'`, `curl -k https://localhost:8502/api/v1/health`, abrir `https://localhost:8501` en el navegador y comprobar que el login funciona (websocket `wss`).
  - Files: `docker-entrypoint.sh`, `sonarr_analyzer/healthcheck.py`, `Dockerfile`, `docker-compose.yml`, `sonarr_analyzer/api.py`
  - Deps: 3, 9

### Checkpoint: TLS
- [x] Criterios de éxito 7 y 8 del spec cumplidos
- [ ] Revisión con el humano

## Phase 5: Pairing

- [x] **Task 11: Códigos de un solo uso y `POST /auth/pair`** (S)
  - Qué: `create_pairing_code` y `redeem_pairing_code` (hash, 5 min, un uso, crea el token); endpoint con el mismo rate limit que el login.
  - Acceptance:
    - Un código usado → 401; un código caducado (más de 5 min, con reloj simulado) → 401.
    - El canje devuelve 201 `{token, user}`.
  - Verify: `pytest tests/test_auth.py tests/test_api.py`
  - Files: `sonarr_analyzer/auth.py`, `sonarr_analyzer/api.py`, `tests/test_auth.py`, `tests/test_api.py`
  - Deps: 4, 5

- [x] **Task 12: "Add mobile device" con QR en My Profile** (M)
  - Qué: `config.public_url()`; un diálogo con el campo "Server address" (precargado con el env o con el host del navegador, puerto 8502 y https si hay TLS), el QR (PNG con `segno`), la hora de caducidad (en lugar de una cuenta atrás, ver el spec) y la huella agrupada de 4 en 4 si hay TLS.
  - Acceptance: al decodificar el QR se obtiene exactamente `sonarranalyzer://pair?v=1&url=…&code=…&fp=…` (sin `fp` si no hay TLS); el código del QR funciona en `/auth/pair`.
  - Verify: `pytest tests/test_app.py` (test que decodifica el payload generado); prueba manual con la cámara del teléfono para ver el texto del QR.
  - Files: `sonarr_analyzer/ui/pages/profile.py`, `sonarr_analyzer/config.py`, `tests/test_app.py`
  - Deps: 6, 10, 11

### Checkpoint: Pairing (servidor completo)
- [x] Los 10 criterios de éxito del spec cumplidos
- [x] Docker end-to-end con y sin TLS: QR → `/auth/pair` → dashboard (con un cliente Python que verifica el pin como la app)
- [ ] Revisión con el humano

## Phase 6: Docs & release (en inglés)

- [x] **Task 13: CHANGELOG, README y versión 0.7.0** (S)
  - Acceptance: `__version__ = "0.7.0"`; `## v0.7.0` con Added/Changed/Security según el spec; el README tiene la sección "Mobile apps" (puerto 8502, `SONARR_ANALYZER_TLS`, enlace a las docs).
  - Verify: `/health` devuelve `0.7.0`; revisión de lectura.
  - Files: `sonarr_analyzer/__init__.py`, `CHANGELOG.md`, `README.md`
  - Deps: checkpoint de pairing

- [x] **Task 14: Sitio, páginas nuevas** (M)
  - Acceptance: existen `mobile-app.md` (descarga, QR, URL + huella, revocar, offline), `api.md` (auth, endpoints, `openapi.json`) y `privacy.md` ("no data collected"); `release-notes.md` incluye v0.7.0; las páginas nuevas aparecen en el sidebar.
  - Verify: (en `sonarr-analyzer-web`) `npm run check && npm run build`
  - Files: `src/content/docs/docs/{mobile-app,api,privacy,release-notes}.md`, `astro.config.mjs`
  - Deps: 13

- [x] **Task 15: Sitio, páginas existentes** (S)
  - Acceptance:
    - `configuration.md` lista las 5 variables nuevas.
    - `security.mdx` cubre tokens, HTTPS obligatorio, pinning, ejemplos de Caddy, NPM y Traefik (`/api` → 8502) y VPN.
    - `installation.mdx` y `upgrading.md` incluyen el puerto 8502 y el paso de 0.6 a 0.7.
  - Verify: `npm run check && npm run build`; revisión de lectura.
  - Files: `src/content/docs/docs/{configuration.md,security.mdx,installation.mdx,upgrading.md}`
  - Deps: 13

### Checkpoint: Complete
- [x] Verde en local lo mismo que corre el CI: `pre-commit` completo, 298 tests, `pip-audit` sin vulnerabilidades y build de Docker
- [x] Docs construyen (`npm run check` y `npm run build` en `sonarr-analyzer-web`, rama `feat/mobile-api-docs`: `e726dfa`, `43b6889`)
- [x] Listo para el tag `v0.7.0`, con revisión del humano

### Al publicar v0.7.0 (lo decide el humano)
- [x] Push de `feat/mobile-api` y PR #1; con el CI en verde, merge a `main` (`5a1a876`). El CI encontró que los fixtures comparaban floats exactos, que difieren entre arm64 y amd64; arreglado antes del merge (`f3c6f37`)
- [x] `CHANGELOG.md` fechado; tag `v0.7.0`; imagen `martitoci/sonarr-analyzer:v0.7.0` y `latest` (amd64 y arm64) en Docker Hub; release de GitHub v0.7.0
- [x] README: la línea "Published: …" y el ejemplo de `docker pull` con la versión (PR #2)
- [x] Sitio (PR #1 de `sonarr-analyzer-web`, merge `64be25a`): en `release-notes.md`, la fecha, el enlace a la release y el tag `v0.7.0` (= `latest`); en `src/consts.ts`, `VERSION = '0.7.0'` y `LATEST_FEATURE`; en `installation.mdx`, la lista "Published"; después, merge de `feat/mobile-api-docs`
- [ ] Cuando salgan las apps: enlaces de TestFlight y APK en `mobile-app.md` del sitio

## Hallazgos fuera de alcance (anteriores a este trabajo, sin tocar)

- [x] `UserManager.authenticate` responde "User account is disabled" **antes** de comprobar la contraseña, así que revela que un usuario desactivado existe sin conocer su contraseña (web y API). Arreglo: comprobar la contraseña antes que `is_active`, en `auth.py`.
- [ ] `outliers_table` titula la columna "MB/min" aunque, sin `mb_per_min`, muestra MB por episodio (la unidad se elige antes del fallback). Fijado tal cual en `tests/test_dashboard.py`; la API ya devuelve la métrica correcta.

## Revisión de la rama (ponytail-review, 2026-11-27): los 6 hallazgos arreglados

- [x] 1. Un error de base de datos al comprobar un token respondía 401 (las apps borran el token): ahora 500 (`17249e7`).
- [x] 2. Detrás de un proxy, todos los clientes compartían la IP del proxy en el rate limit: `FORWARDED_ALLOW_IPS` documentado en `docker-compose.yml`, y falta en las docs del sitio, en la tarea 15 (`16a7f94`).
- [x] 3. El rate limit guardaba para siempre las IPs que no volvían: se olvidan pasado un tope de 10 000 (`16a7f94`).
- [x] 4. El login de la API devolvía el texto de las excepciones: ahora "Sign-in failed" (`4f39be8`).
- [x] 5–6. `_num` duplicado y `API_PORT` en el módulo del healthcheck: limpiados (`dd86a56`).

## Audit del repo (ponytail-audit, 2026-11-27): los 5 hallazgos arreglados

- [x] 1. El bloqueo tras 5 contraseñas malas no aguantaba intentos en paralelo (20 comprobadas, cuenta sin bloquear): ahora el intento se cuenta de forma atómica antes de bcrypt; 100 en paralelo comprueban 5 (`592d350`).
- [x] 2. `has_users()` devolvía `False` ante un error y mostraba "Create the first account": ahora lanza la excepción (`592d350`).
- [x] 3. El login web mostraba el texto de las excepciones: ahora "Sign-in failed" en `authenticate`, para la web y la API (`592d350`).
- [x] 4. La API key de Sonarr seguía las redirecciones hacia otros hosts: redirecciones desactivadas, con un error claro en los 3xx (`36c3496`, `ef354fb`).
- [x] 5. Código sin uso borrado: `metric_label`, `date_free_space_runs_out`, `runway_gain_days` (`07c3c70`).
