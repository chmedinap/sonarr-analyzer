# Capability Map: App móvil (iOS / Android) para Sonarr Analyzer

Status: approved (2026-11-27)

Objetivo: una app móvil que se conecte al servidor self-hosted de Sonarr Analyzer y muestre
la misma información que hoy muestra la web (dashboard, forecast, candidatos, outliers,
cambios, schedules), con la misma autenticación por usuario y el mismo aislamiento de datos.

## Módulos

| Module id    | Responsabilidad | Depende de | Repo |
|--------------|-----------------|------------|------|
| `api-auth`    | Tokens de acceso por dispositivo, revocables y sin caducidad: login → token, validar, listar y revocar (desde "My Profile") | — | sonarr-analyzer |
| `api-read`    | Endpoints JSON de solo lectura (FastAPI) sobre lo que ya calculan `overview.py` / `storage.py`, más el proceso y el puerto en Docker | `api-auth` | sonarr-analyzer |
| `server-tls`  | HTTPS opcional con certificado autofirmado generado en el primer arranque (web 8501 y API 8502), más docs de reverse proxy | — | sonarr-analyzer |
| `ios-app`     | App iOS: conectar a un servidor, confiar en el certificado (pinning), login, selector de instancia y pantallas de solo lectura. Distribución por TestFlight | `api-read`, `server-tls` | sonarr-analyzer-ios |
| `android-app` | Lo mismo para Android. Distribución por APK firmado | `api-read`, `server-tls` | sonarr-analyzer-and |

Build order: `api-auth`, `server-tls` → `api-read` → `ios-app`, `android-app` (en paralelo)

Contrato entre servidor y apps: el OpenAPI que genera FastAPI (`/api/v1/openapi.json`). Vive en
el spec de `api-read` y las dos apps tipan su cliente a partir de él.

La documentación y las release notes no son un módulo: cada spec incluye las páginas de docs y
la entrada del CHANGELOG que la acompañan (ver "Documentación" más abajo).

## 1. Qué cambia en el servidor

> Propuesta inicial. El contrato vigente (endpoints, emparejamiento y TLS) está en [SPEC-mobile-api.md](SPEC-mobile-api.md).

Hoy **no existe API**. Todo es Streamlit: los datos se leen de SQLite y se pintan con `st.*`.
La lógica ya está separada de la UI, y eso es lo que hace barato este cambio:

- `load_overview()` (overview.py) ya arma el dashboard entero sin llamar a Sonarr.
- `HistoryDatabase` (storage.py) ya expone fechas, tendencias, `compare_dates`, schedules y el CSV.
- `UserManager.authenticate()` ya tiene bcrypt, lockout y timing constante.
- `ui/library.py` (`candidates_table`, `outliers_table`, `changes_table`) arma las tablas a partir de DataFrames.

Cambios propuestos:

1. **Nuevo proceso API** (`sonarr_analyzer/api.py`), lanzado por `docker-entrypoint.sh` igual que
   hoy se lanza el scheduler (mismo patrón de restart loop y de `setpriv`). Puerto nuevo `8502`.
   Streamlit no puede servir endpoints REST propios, así que tiene que ser otro proceso.
2. **Tabla `api_tokens`** en `users.db` (migración 4 en auth.py): `id, user_id, name (dispositivo),
   token_hash (sha256), created_at, last_used_at`. El token se muestra una sola vez y se guarda
   solo su hash.
3. **Endpoints v1** (todos con `Authorization: Bearer <token>` salvo login y health):

   | Método | Ruta | Fuente existente |
   |---|---|---|
   | GET  | `/api/v1/health` | — (versión del servidor, para chequear compatibilidad) |
   | POST | `/api/v1/auth/token` | `UserManager.authenticate` → crea token |
   | DELETE | `/api/v1/auth/token` | revoca el token actual (logout) |
   | GET  | `/api/v1/me` | `UserManager.get_user` |
   | GET  | `/api/v1/instances` | `TokenManager.list_instances` (**sin** URL ni API key de Sonarr) |
   | GET  | `/api/v1/instances/{name}/overview` | `load_overview` + `library_metrics` |
   | GET  | `/api/v1/instances/{name}/trends` | `get_global_trends` / `fit_storage_trend` |
   | GET  | `/api/v1/instances/{name}/analyses` | `get_analysis_dates` |
   | GET  | `/api/v1/instances/{name}/analyses/{date}` | `load_analysis` (candidatos y outliers) |
   | GET  | `/api/v1/instances/{name}/changes?from=&to=` | `compare_dates` |
   | GET  | `/api/v1/schedules` | `list_schedules` |

4. **UI "My Profile"**: sección "Mobile devices" para listar y revocar tokens.
5. **Docker**: `EXPOSE 8502`, puerto en `docker-compose.yml` y healthcheck del proceso API.

## 2. Limitantes actuales y cómo resolverlas

| # | Limitante | Impacto en móvil | Solución propuesta |
|---|---|---|---|
| L1 | No hay API; solo UI Streamlit | La app no tiene de dónde leer | Proceso API aparte que reusa los módulos de dominio (ver §1) |
| L2 | La sesión vive en `st.session_state` (memoria del navegador/websocket) | No hay credencial reutilizable | Tokens por dispositivo, revocables, con hash en DB (`api-auth`) |
| L3 | El servidor es LAN y HTTP (puerto 8501) | iOS (ATS) y Android (API 28+) bloquean HTTP en claro por defecto; fuera de casa no hay acceso | Documentar reverse proxy con HTTPS (Caddy/Traefik/NPM) o VPN (Tailscale/WireGuard). La app exige `https://`, salvo una excepción explícita para IPs privadas |
| L4 | Un solo puerto expuesto | — | Puerto 8502 para la API, o una sola entrada vía reverse proxy (`/api` → 8502) |
| L5 | Los datos salen como `pandas.DataFrame` con NaN y fechas como texto `%Y-%m-%d %H:%M:%S` sin zona | JSON inválido (NaN) y fechas ambiguas | Serializar NaN → `null`, fechas ISO 8601 con offset del `TZ` del servidor y un esquema estable por endpoint |
| L6 | El lockout es por cuenta, no por IP | Un atacante en internet puede bloquear cuentas | Mantener el lockout. Rate-limit por IP en `/auth/token` y recomendar exponerlo solo tras VPN/proxy |
| L7 | Ejecutar un análisis es síncrono y largo, dentro de Streamlit | No se puede lanzar desde el móvil y esperar | Fuera de V1. Más adelante: endpoint que marca el schedule como vencido (`next_run = now`) y deja que el scheduler, que ya existe, lo ejecute |
| L8 | Las API keys de Sonarr están cifradas en el servidor | Riesgo si la API las devolviera | La API **nunca** devuelve `sonarr_url` ni `api_token`. El móvil no habla con Sonarr directamente |
| L9 | Sin versionado de contrato | Una app vieja se rompe con un servidor nuevo | Prefijo `/api/v1` y `server_version` + `api_version` en `/health`. La app muestra "actualiza el servidor" si no es compatible |
| L10 | SQLite compartido por 3 procesos (web, scheduler, API) | Bloqueos | Ya se usa `BUSY_TIMEOUT_MS` en `db.connect`. La API es solo lectura, salvo la tabla de tokens |

## 3. Documentación y release notes (se escribe con cada módulo)

Las docs y el CHANGELOG existentes están en inglés, así que esto también va en inglés.

- `sonarr-analyzer/CHANGELOG.md`: entrada `v0.7.0` con Added (API, device tokens, puerto 8502)
  y Security (token hash, sin secretos de Sonarr en la API).
- `sonarr-analyzer-web/src/content/docs/docs/release-notes.md`: misma entrada para usuarios.
- Página nueva `docs/mobile-app.md`: instalar la app, conectar al servidor, login y revocar dispositivos.
- Página nueva `docs/api.md`: referencia de endpoints y autenticación.
- `docs/installation.mdx` y `docs/configuration.md`: puerto 8502 y variables nuevas.
- `docs/security.mdx`: modelo de tokens y exposición segura (reverse proxy/VPN, HTTPS).
- `docs/upgrading.md`: de 0.6 a 0.7 (mapear el puerto nuevo; la migración es automática).

## Requisitos V1 (entrevista, 2026-11-27)

- **Pantallas:** solo el Dashboard (las 7 métricas, top candidatos, outliers, cambios y mini forecast) y un **detalle de serie** al tocar una fila (tamaño, codec, MB/min, ahorro estimado e historial de tamaño).
- **Instancias:** un servidor por app, con selector entre las instancias de Sonarr del usuario.
- **Acciones:** ninguna. Solo lectura; pull-to-refresh vuelve a leer del servidor.
- **Usuarios:** cualquier usuario de Sonarr Analyzer. Enlace público de TestFlight cuando haya cuenta de Apple y APK en GitHub Releases, ambos enlazados desde el sitio. Hace falta guía de conexión y política de privacidad.
- **Idioma:** inglés, con los textos preparados para traducir (String Catalog / strings.xml).
- **OS mínimo:** iOS 17 y Android 10 (API 29). Solo teléfono, en vertical.
- **Seguridad en el dispositivo:** token en Keychain / Keystore. Sin bloqueo biométrico.
- **Diseño:** los colores de `.streamlit/config.toml` (claro y oscuro según el sistema) con componentes nativos (SwiftUI / Material 3).
- **Telemetría:** ninguna. La app solo habla con el servidor del usuario.
- **Cuenta de Apple:** todavía no hay. V1 de iOS corre en el simulador y en un iPhone propio con firma gratuita; TestFlight queda como paso pendiente.
- **APK:** GitHub Actions al crear un tag `v*`: tests, firma con la keystore en Secrets, APK y su SHA-256 en GitHub Releases.
- **Conexión:** las dos formas. QR desde My Profile ("Add mobile device", con URL, huella del cert y un código de un solo uso que vale 5 min) como camino principal, y URL + usuario/contraseña con confirmación manual de la huella como alternativa.
- **Sin conexión:** se muestra la última respuesta guardada en disco por instancia, con un banner "Offline · data from <fecha>".

## Fuera de alcance (V1)

- Lanzar análisis, editar schedules o instancias desde el móvil (L7). Va a V2, porque V1 es solo lectura.
- Push notifications (por ejemplo, outlier nuevo o disco a N días de llenarse): necesitan un relay (APNs/FCM) que un servidor self-hosted no tiene.
- Gestión de usuarios desde el móvil: queda solo en la web.
- Modo offline o caché más allá de la última respuesta.

## Decisiones (2026-11-27)

1. **API:** FastAPI + uvicorn (2 dependencias nuevas, aprobadas).
2. **Stack móvil:** nativo, Swift/SwiftUI (`sonarr-analyzer-ios`) y Kotlin/Jetpack Compose (`sonarr-analyzer-and`), en dos repos separados.
3. **HTTPS:** las dos opciones. Docs de reverse proxy y, además, `SONARR_ANALYZER_TLS=self-signed`, que genera
   cert y clave en `/app/data` con `cryptography` (ya instalada, sin dependencias nuevas). Las apps confían en el cert
   por pinning de huella SHA-256 al conectar por primera vez (el usuario confirma la huella, que se muestra en la web y en los logs).
4. **Tokens:** revocables y sin caducidad.
5. **Distribución:** TestFlight (iOS) y APK firmado (Android). Nada de App Store ni Google Play en V1.
