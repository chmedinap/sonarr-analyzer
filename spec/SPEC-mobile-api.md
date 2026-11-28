# Spec: API para apps móviles, tokens por dispositivo y HTTPS autofirmado — V1 (servidor v0.7.0)

Status: approved (2026-11-27)
Módulos del [capability map](capability-map.md): `api-auth`, `server-tls`, `api-read`
Consumidores: [sonarr-analyzer-ios/spec/SPEC.md](../../sonarr-analyzer-ios/spec/SPEC.md),
[sonarr-analyzer-and/spec/SPEC.md](../../sonarr-analyzer-and/spec/SPEC.md)

Este spec reemplaza la tabla de endpoints propuesta en el capability map §1.

## Objective

Que las apps iOS y Android muestren el Dashboard de un usuario de Sonarr Analyzer, con los mismos
datos que la web y sin que la web cambie de comportamiento.

Usuarios: cualquier persona que hospede Sonarr Analyzer (Docker) y quiera ver su biblioteca
desde el teléfono, en la LAN, por VPN o detrás de un reverse proxy.

Historias:
1. Como usuario, en My Profile pulso "Add mobile device", escaneo el QR con la app y quedo conectado sin escribir la contraseña.
2. Como usuario, alternativamente escribo la URL del servidor en la app y hago login con usuario y contraseña.
3. Como usuario, en My Profile veo mis dispositivos (nombre, alta, último uso) y revoco cualquiera.
4. Como usuario sin reverse proxy, pongo `SONARR_ANALYZER_TLS=self-signed` y la web y la API pasan a HTTPS con un certificado generado, cuya huella veo en My Profile y en los logs.
5. Como app, leo en una sola llamada todo el Dashboard de una instancia y, en otra, el detalle de una serie.

## Tech Stack

- Python 3.12, la misma imagen de Docker (`python:3.12-slim-trixie`).
- **Nuevo (runtime):** `fastapi==0.165.0` (trae `pydantic` 2.14) y `segno==1.6.6` (QR en Python puro).
  `uvicorn==0.54.0` y `starlette` 1.10 ya llegaban con Streamlit 1.67; uvicorn se fija igual porque el
  entrypoint lo ejecuta directamente (sin el extra `[standard]`). Todo con wheels para amd64/arm64
  (el Dockerfile usa `--only-binary=:all:`).
- **Nuevo (dev):** `httpx2==2.16.2` para `fastapi.testclient` (Starlette 1.x depreca `httpx` simple).
- Ya instalados y reutilizados: `cryptography` (cert autofirmado), `bcrypt`, `pandas`, SQLite vía `sonarr_analyzer.db`.

## Diseño

### `api-auth`: tokens por dispositivo y emparejamiento

Migración nueva en `auth.py` (`_migration_4_api_tokens`) sobre `users.db`:

```sql
CREATE TABLE api_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    device_name TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,      -- sha256 hex; el token en claro nunca se guarda
    created_at TEXT NOT NULL,
    last_used_at TEXT
);
CREATE TABLE pairing_codes (
    code_hash TEXT PRIMARY KEY,           -- sha256 hex
    user_id INTEGER NOT NULL,
    expires_at TEXT NOT NULL,             -- created + 5 min
    used_at TEXT
);
```

Métodos nuevos en `UserManager` (todo en el mismo archivo, sin clase nueva):
- `create_api_token(user_id, device_name) -> str`: el token es `"sa_" + secrets.token_urlsafe(32)`; devuelve el valor en claro una sola vez.
- `user_for_token(token) -> Optional[Dict]`: busca por hash y devuelve `None` si el usuario no existe o está inactivo. Actualiza `last_used_at` solo si pasaron más de 5 min, para no escribir en cada request.
- `list_api_tokens(user_id)` y `revoke_api_token(user_id, token_id)`: siempre filtrados por `user_id`.
- `create_pairing_code(user_id) -> str` y `redeem_pairing_code(code, device_name) -> Optional[Tuple[Dict, str]]`: el código es de un solo uso, caduca a los 5 min y canjearlo crea un token.
- `update_password` revoca todos los tokens del usuario. `delete_user` borra sus tokens y códigos.

### `server-tls`: HTTPS autofirmado opcional

- Módulo nuevo `sonarr_analyzer/tls.py`:
  - `ensure_self_signed(data_dir) -> Path`: si faltan `data/tls/cert.pem` y `data/tls/key.pem`, los genera con `cryptography` (EC P-256, 10 años de validez). La clave se crea con modo 0600, como `.master.key`.
  - Los SAN del certificado son `localhost`, el hostname del contenedor y `SONARR_ANALYZER_TLS_HOSTNAMES` (lista separada por comas de hosts o IPs).
  - `fingerprint(cert_path) -> str` devuelve el SHA-256 del certificado DER, en hex minúscula.
  - `python -m sonarr_analyzer.tls` asegura que exista el certificado e imprime la huella.
- `docker-entrypoint.sh`: con `SONARR_ANALYZER_TLS=self-signed`, ejecuta `python -m sonarr_analyzer.tls` (ya como appuser) antes de lanzar procesos y exporta:
  - `STREAMLIT_SERVER_SSL_CERT_FILE` y `STREAMLIT_SERVER_SSL_KEY_FILE` para la web;
  - los mismos paths para uvicorn (`--ssl-certfile`, `--ssl-keyfile`).
- Healthcheck: `python -m sonarr_analyzer.healthcheck` sustituye al one-liner de `Dockerfile` y `docker-compose.yml`. Elige http o https según `SONARR_ANALYZER_TLS` y, en https, no verifica el certificado, porque es local. Comprueba 8501 y, si la API está activa, 8502. **Sin esto, activar TLS deja el contenedor "unhealthy".**
- Para rotar el certificado se borra `data/tls/` y se reinicia. Los dispositivos tienen que volver a emparejarse (lo dicen las docs).

### `api-read`: la API

- `sonarr_analyzer/api.py`: `app = FastAPI(openapi_url="/api/v1/openapi.json", docs_url=None, redoc_url=None)`.
- Lanzamiento: `docker-entrypoint.sh` añade un `start_api`, con el mismo patrón de restart loop y `setpriv` que `start_scheduler`:
  `uvicorn sonarr_analyzer.api:app --host 0.0.0.0 --port 8502 --proxy-headers`.
  Se desactiva con `SONARR_ANALYZER_API=0`. La IP del proxy de confianza se configura con `FORWARDED_ALLOW_IPS`, que uvicorn ya lee.
- `Dockerfile`: `EXPOSE 8502`. `docker-compose.yml` añade el puerto `"8502:8502"`.
- Sin CORS: los clientes son apps nativas, no navegadores.
- Auth: dependencia `current_user` que lee `Authorization: Bearer <token>` y llama a `user_for_token`; si falla responde 401.
- Rate limit en memoria por IP en `/auth/token` y `/auth/pair`: 10 intentos fallidos en 10 minutos dan 429. El lockout por cuenta que ya existe se mantiene.
- Errores: el formato estándar de FastAPI, `{"detail": "..."}`.
- Fechas: ISO 8601 con offset, interpretando las fechas guardadas en el `TZ` del servidor.
- Números: crudos, en GB, MB y días. Las apps formatean. `NaN` se convierte en `null`.
- **Nunca** salen en ninguna respuesta `sonarr_url`, `api_token` ni hashes.

Lógica de selección compartida: lo que hoy deciden `candidates_table`, `outliers_table` y `changes_table`
(`ui/library.py`), es decir, qué series entran, en qué orden, y los textos `kind`/`why`, se mueve a un módulo
sin Streamlit, `sonarr_analyzer/dashboard.py`. Las tablas de la web pasan a formatear lo que ese módulo devuelve,
y la API lo serializa. La web tiene que verse igual que antes.

## Contrato v1

Todo cuelga de `/api/v1`. Las respuestas son JSON; los ejemplos son abreviados.

| Método | Ruta | Auth | Respuesta |
|---|---|---|---|
| GET | `/health` | no | `{"server_version": "0.7.0", "api_version": 1, "tls": "self-signed" \| "none"}` |
| POST | `/auth/token` | no | body `{username, password, device_name}` → 201 `{token, user: {id, username}}` · 401 · 429 |
| POST | `/auth/pair` | no | body `{code, device_name}` → 201 `{token, user}` · 401 (código inválido, usado o caducado) · 429 |
| DELETE | `/auth/token` | sí | revoca el token del request → 204 |
| GET | `/me` | sí | `{id, username}` |
| GET | `/instances` | sí | `[{name, last_status: "ok"\|"error"\|null, last_checked_at}]` |
| GET | `/instances/{name}/dashboard` | sí | ver abajo · 404 si la instancia no es del usuario |
| GET | `/instances/{name}/series/{series_id}` | sí | ver abajo · 404 |

`GET /instances/{name}/dashboard` (todo sale de `load_overview` + `dashboard.py`):

```json
{
  "instance": "default",
  "generated_at": "2026-11-27T10:00:00-05:00",
  "latest_analysis": {"date": "...", "mode": "full", "source": "scheduled", "triggered_by": null, "duration_s": 42.1},
  "metrics": {
    "series": 312, "series_delta": 2,
    "episodes": 14820, "episodes_delta": 31,
    "storage_gb": 18234.5, "storage_delta_gb": 41.2,
    "disk_free_gb": 3120.0, "disk_total_gb": 24000.0,
    "runway": {"status": "ok", "days": 410.0, "date": "...", "earliest": "...", "latest": "..."},
    "runway_with_reencode_days": 520.0,
    "recoverable_gb": 1830.2, "candidate_count": 27,
    "outliers": 9, "outliers_delta": -1
  },
  "forecast": {
    "points": [{"date": "...", "storage_gb": 18100.0}],
    "gb_per_month": 95.3, "r_squared": 0.97, "capacity_gb": 21354.5,
    "projection": [{"date": "...", "storage_gb": 18500.0}]
  },
  "candidates": [{"series_id": 1, "title": "...", "codec": "h264", "quality": "Bluray-1080p",
                  "size_gb": 120.4, "mb_per_min": 18.2, "target_mb_per_min": 9.1, "saving_gb": 60.1}],
  "outliers": [{"series_id": 2, "title": "...", "codec": "hevc", "metric": "mb_per_min", "value": 40.2,
                "times_avg": 3.1, "z_score": 3.4, "kind": "High bitrate", "why": "..."}],
  "changes": [{"series_id": 3, "title": "...", "status": "Grown", "size_change_gb": 12.0, "episodes_change": 4}],
  "schedule": {"enabled": true, "frequency_hours": 24, "mode": "full", "last_run": "...", "next_run": "...",
               "last_status": "ok", "last_error": null}
}
```

- Cada lista trae como máximo 5 elementos, como el Dashboard web.
- `runway.status` vale `"ok"`, `"not_growing"` o `"unknown"`. Los demás campos de `runway` son `null` si no es `"ok"`.
- Sin análisis, la respuesta es 200 con `latest_analysis: null`, listas vacías y métricas en `null`.
- `forecast.projection` son 2 puntos de la recta del trend: la última fecha y el `runway.date` (o 6 meses después si no hay runway). Sin trend: `[]`, y `gb_per_month`, `r_squared` y `capacity_gb` son `null`.
- `forecast.capacity_gb` es la línea de capacidad del gráfico web: el tamaño actual según el trend más el espacio libre.
- `instances[].last_status` traduce el resultado guardado del último test de conexión: `connected` → `"ok"`, `unreachable` → `"error"`, nunca probado → `null`.
- Ejemplos completos y vigentes: `tests/fixtures/api/*.json`. Los valida `tests/test_api.py`, y `UPDATE_API_FIXTURES=1` los regenera.

`GET /instances/{name}/series/{series_id}`:

```json
{
  "series_id": 1, "title": "...", "year": "2019", "status": "continuing",
  "latest": {"date": "...", "episode_count": 40, "size_gb": 120.4, "avg_size_mb": 3010.0, "mb_per_min": 18.2,
             "codec": "h264", "quality": "Bluray-1080p", "saving_gb": 60.1, "target_mb_per_min": 9.1,
             "z_score": 2.1, "is_outlier": true},
  "history": [{"date": "...", "size_gb": 110.0}]
}
```

`history` sale de `get_time_series(user_id, series_id, "total_size_gb", instance)`.
- `latest` es la fila de la serie en el análisis más reciente que la incluye (una serie que ya no está en Sonarr conserva su último dato).
- Si Sonarr no aportó el dato, `year` llega como `"N/A"` y `status`, `codec` y `quality` como `"Unknown"`: son los valores por defecto que ya guarda `storage.py`.
- Errores: 404 si la serie no tiene historial en esa instancia o la instancia no es del usuario; 422 (validación de FastAPI) si `series_id` no es un entero.

### My Profile (web)

En `ui/pages/profile.py`, sección nueva "Mobile devices":
- Tabla de dispositivos (nombre, alta, último uso), cada uno con un botón "Revoke".
- "Add mobile device" abre un diálogo con:
  - un campo "Server address" (la dirección que usará el teléfono), precargado con `SONARR_ANALYZER_PUBLIC_URL` o, si no existe, con el host del navegador, puerto 8502 y `https` si TLS está activo;
  - el QR (`segno`, SVG), que se regenera al cambiar el campo;
  - la hora de caducidad ("Expires at HH:MM and works once"). Cada vez que se abre el diálogo se crea un código nuevo; mientras sigue abierto se reutiliza el mismo, aunque se edite la dirección. (Una cuenta atrás en vivo obligaría a re-ejecutar el diálogo cada segundo.)
- Payload del QR: `sonarranalyzer://pair?v=1&url=<url-encoded base>&code=<code>&fp=<sha256>`. `fp` solo va si TLS es autofirmado.
- La huella del certificado se muestra en texto, agrupada de 4 en 4, para el camino de URL + login.

## Commands

```
Setup:        pip install -r requirements-dev.txt && pre-commit install
Test:         pytest -q
Coverage:     pytest --cov=sonarr_analyzer --cov-report=term-missing
Lint/format:  pre-commit run --all-files            # black (100) + isort
Run web:      streamlit run app.py
Run API:      uvicorn sonarr_analyzer.api:app --port 8502 --reload
Self-signed:  SONARR_ANALYZER_TLS=self-signed python -m sonarr_analyzer.tls
Docker:       docker build -t sonarr-analyzer:dev . && docker run --rm -p 8501:8501 -p 8502:8502 \
                -e SONARR_ANALYZER_TLS=self-signed sonarr-analyzer:dev
Smoke:        curl -k https://localhost:8502/api/v1/health
Audit deps:   pip-audit -r requirements.txt
```

## Project Structure

```
sonarr_analyzer/
  api.py            → NUEVO: app FastAPI, dependencias de auth, rate limit y serialización
  dashboard.py      → NUEVO: selección de candidatos, outliers y cambios (sin Streamlit)
  tls.py            → NUEVO: cert autofirmado y huella; `python -m sonarr_analyzer.tls`
  healthcheck.py    → NUEVO: healthcheck http/https para Docker
  auth.py           → migración 4: api_tokens y pairing_codes, y sus métodos
  config.py         → tls_mode(), tls_hostnames(), api_enabled(), public_url()
  ui/library.py     → las tablas llaman a dashboard.py y solo formatean
  ui/pages/profile.py → sección "Mobile devices"
tests/
  test_api.py       → NUEVO: contrato, auth, aislamiento y rate limit (TestClient)
  test_dashboard.py → NUEVO: selección y orden, igual que la web
  test_tls.py       → NUEVO: generación, modo 0600, huella estable y SAN
  test_auth.py      → tokens, emparejamiento, revocación al cambiar la contraseña o borrar el usuario
  test_migrations.py → migración 4 sobre un users.db v0.6
docker-entrypoint.sh, Dockerfile, docker-compose.yml → API, TLS y healthcheck
spec/               → capability-map.md y este spec
```

## Code Style

El del repo: black 100, isort, `typing` (`Dict`, `Optional`), docstrings cortos, `logger.exception`
en los `except` y retornos `Tuple[bool, str]` en managers. Los endpoints son finos: delegan en los módulos de dominio.

```python
@app.get("/api/v1/instances/{name}/series/{series_id}")
def series_detail(name: str, series_id: int, user: Dict = Depends(current_user)) -> Dict:
    """Latest row and size history of one series (404 for instances of other users)."""
    _require_instance(user["id"], name)
    detail = dashboard.series_detail(_history_db(), user["id"], name, series_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Series not found")
    return detail
```

## Testing Strategy

- pytest, en `tests/`, con los fixtures de `conftest.py` (data dir temporal).
- **Contrato:** en `test_api.py`, cada endpoint con un usuario y datos sembrados vía `HistoryDatabase.save_analysis`. Se comprueban las claves y tipos del JSON de este spec, que no haya `NaN` ni `sonarr_url`/`api_token`, y los 401, 404 y 429.
- **Fixtures compartidos:** `test_api.py` valida y guarda las respuestas de ejemplo en `tests/fixtures/api/*.json` (dashboard completo, dashboard vacío, serie, health e instancias). Las dos apps copian esos archivos a sus tests, y así el contrato se prueba en los tres repos con los mismos datos.
- **Aislamiento:** el usuario B nunca ve instancias, series ni tokens del usuario A, ni siquiera adivinando nombres o ids.
- **No regresión web:** `test_app.py` y el resto de la suite pasan sin tocar sus aserciones. `test_dashboard.py` fija que la selección es la misma que antes del refactor.
- **TLS:** cert y clave generados una sola vez, clave con modo 0600 y huella igual a `openssl x509 -fingerprint -sha256`.
- **Docker (manual, antes del release):** el contenedor con y sin `SONARR_ANALYZER_TLS` queda "healthy", y `curl` a `/health` en los dos puertos responde.
- La cobertura de los archivos nuevos no debe quedar por debajo de la media del repo (ver `--cov`).

## Documentation & Release Notes (en inglés, parte de este módulo)

- `CHANGELOG.md`: `## v0.7.0`. Added: mobile API (port 8502), device tokens and QR pairing, self-signed HTTPS.
  Changed: healthcheck. Security: hashed tokens, no Sonarr secrets in the API, rate limit.
- `README.md`: sección "Mobile apps", con el puerto 8502 y `SONARR_ANALYZER_TLS`.
- Sitio (`sonarr-analyzer-web/src/content/docs/docs/`):
  - `release-notes.md`: v0.7.0.
  - **nuevo** `mobile-app.md`: descargar (TestFlight/APK), conectar por QR o URL, huella, revocar, offline.
  - **nuevo** `api.md`: autenticación, endpoints y enlace a `openapi.json`.
  - **nuevo** `privacy.md`: "las apps no recogen datos; solo hablan con tu servidor" (Apple la exige para TestFlight externo).
  - `configuration.md`: `SONARR_ANALYZER_API`, `SONARR_ANALYZER_TLS`, `SONARR_ANALYZER_TLS_HOSTNAMES`, `SONARR_ANALYZER_PUBLIC_URL`, `FORWARDED_ALLOW_IPS`.
  - `security.mdx`: modelo de tokens, por qué HTTPS es obligatorio, pinning, y ejemplos de reverse proxy (Caddy, Nginx Proxy Manager, Traefik) con `/api` → 8502, más VPN (Tailscale/WireGuard).
  - `installation.mdx` y `upgrading.md`: puerto 8502. De 0.6 a 0.7 la migración es automática; solo hay que mapear el puerto.

## Boundaries

- **Always:** filtrar por `user_id` en cada consulta; guardar solo hashes de tokens y códigos; correr `pytest` y `pre-commit` antes de dar una tarea por cerrada; que las migraciones sean aditivas y probadas desde v0.6; mantener los mensajes de error genéricos en auth.
- **Ask first:** cualquier dependencia más allá de fastapi, uvicorn, segno y httpx; cambiar los puertos; cambiar el esquema de tablas existentes (no solo añadir); cambiar el comportamiento visible de cualquier página web distinta de My Profile; añadir endpoints de escritura.
- **Never:** devolver `sonarr_url`, la API key de Sonarr, hashes o la master key; aceptar el token por query string; loguear tokens o códigos; desactivar el lockout existente; escribir en `history`, `analysis_summary` o `schedules` desde la API.

## Success Criteria

1. Un `users.db` v0.6 migra solo al arrancar v0.7, y los usuarios existentes siguen entrando en la web.
2. `POST /auth/token` con credenciales válidas devuelve un token; con inválidas, 401 y el contador de lockout sube; con 11 fallos desde la misma IP en 10 minutos, 429.
3. Un código de emparejamiento canjeado una vez da 401 en el segundo intento, y da 401 a los 5 min aunque no se haya usado.
4. Al revocar en My Profile, ese token recibe 401 en el siguiente request. Cambiar la contraseña revoca todos; desactivar el usuario los invalida.
5. `/instances/{name}/dashboard` devuelve los mismos números, top 5 y orden que el Dashboard web para los mismos datos (test con datos sembrados).
6. Ninguna respuesta contiene `NaN`, `sonarr_url` ni `api_token` (test que recorre todos los endpoints).
7. Con `SONARR_ANALYZER_TLS=self-signed`, la web en 8501 y la API en 8502 responden por HTTPS con el mismo certificado; la huella de los logs, la de My Profile y la de `openssl` coinciden; el contenedor queda "healthy".
8. Sin `SONARR_ANALYZER_TLS`, todo funciona como en v0.6 más la API en 8502 por HTTP (para usar detrás de un proxy).
9. El QR de My Profile, decodificado, tiene exactamente el formato `sonarranalyzer://pair?...` de este spec.
10. Todos los tests existentes pasan sin modificar sus aserciones.

## Out of Scope (Deferred)

- Endpoints de escritura (lanzar análisis, pausar schedules): V2, porque V1 es solo lectura.
- Push notifications: necesitan un relay APNs/FCM.
- Certificado propio (`SONARR_ANALYZER_TLS=custom` con paths): quien lo tiene usa reverse proxy.
- Let's Encrypt/ACME integrado: depende de DNS público y puertos abiertos.
- Expiración de tokens: decidido "revocables sin caducidad".
- Endpoints de History, Analysis completo y Scheduler: las apps V1 solo tienen Dashboard y detalle de serie.

## Decisiones (aprobadas 2026-11-27)

1. Cambiar la contraseña revoca todos los dispositivos.
2. `segno` aprobado para el QR.
3. La API viene activada por defecto (`SONARR_ANALYZER_API=1`).
4. Las apps exigen HTTPS siempre.
