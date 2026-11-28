# Implementation Plan: API para apps móviles (servidor v0.7.0)

Source spec: [spec/SPEC-mobile-api.md](../spec/SPEC-mobile-api.md) (módulos `api-auth`, `server-tls`, `api-read`)
Tareas: [tasks/todo.md](todo.md)

## Overview

Un proceso FastAPI nuevo (puerto 8502), lanzado por el entrypoint igual que el scheduler, expone en solo
lectura el Dashboard y el detalle de serie que hoy calcula la web. Se autentica con tokens por dispositivo,
creados con login o con el QR de My Profile, y puede servir HTTPS con un certificado autofirmado. La web no
cambia, salvo My Profile.

## Architecture Decisions

- **Refactor primero (tarea 1).** La selección de candidatos, outliers y cambios sale de `ui/library.py` a
  `dashboard.py` antes de escribir la API. Así "la API y la web muestran lo mismo" lo garantiza el código
  compartido y no un test frágil, y el riesgo de regresión en la web se paga al principio, cuando es barato.
- **Una sola migración (`_migration_4_api_tokens`)** crea `api_tokens` y `pairing_codes` juntas. La lógica de
  emparejamiento llega después (fase 5), pero el esquema se migra una sola vez.
- **Rebanadas verticales.** Cada fase termina con algo usable de punta a punta con `curl` o con la web:
  login → token → `/me` → revocar en la web → 401.
- **TLS independiente de la API.** `tls.py` no depende de nada de la API, y su cableado en Docker toca los
  mismos archivos que la fase 1. Va después de la lectura para no tener dos cambios a la vez en
  `docker-entrypoint.sh`.
- **Fixtures del contrato** (`tests/fixtures/api/*.json`): los genera y valida `test_api.py`. Son el entregable
  que desbloquea a las apps iOS y Android, y existen al cerrar la fase 3.
- **Tarea 10 junta dos cosas a propósito** (TLS en el entrypoint + healthcheck): por separado, la primera dejaría el contenedor "unhealthy" entre tareas.
- **Fallar rápido con TLS:** la tarea 3 incluye un spike de 15 minutos con Streamlit sobre HTTPS, para que el riesgo del websocket `wss` aparezca en la fase 1 y no en la 4.
- **Docs al final, pero dentro del plan:** CHANGELOG, README y sitio son tareas con su propio criterio de aceptación.

## Phases

1. **Foundation:** tareas 1–3 (refactor, esqueleto de la API, proceso en Docker)
2. **Auth slice:** tareas 4–6 (tokens, endpoints de auth, dispositivos en My Profile)
3. **Read slice:** tareas 7–8 (dashboard, serie y fixtures). **Desbloquea las apps.**
4. **TLS:** tareas 9–10 (cert autofirmado, entrypoint y healthcheck)
5. **Pairing:** tareas 11–12 (código de un solo uso, QR en My Profile)
6. **Docs & release:** tareas 13–15

Con checkpoint tras cada fase (ver `todo.md`).

## Parallelization

- Las tareas 9–10 (TLS) pueden ir en paralelo con las fases 2–3, si se cuida el conflicto en `docker-entrypoint.sh`.
- Las docs del sitio (14–15) pueden empezar cuando cierre la fase 3; el contrato ya es estable.
- **Las apps iOS y Android pueden empezar cuando cierre la fase 3** (con los fixtures), sin esperar TLS ni QR:
  en desarrollo usan URL + login contra un servidor detrás de un proxy, o la fase 4 ya hecha.

## Risks and Mitigations

| Riesgo | Impacto | Mitigación |
|---|---|---|
| fastapi/uvicorn exigen versiones de `starlette`, `anyio` o `click` que choquen con las que fija Streamlit 1.67 | Alto: la imagen no construye | Tarea 2 instala todo junto y corre `pip check` (ya está en CI) **antes** de escribir más código; se elige la versión de FastAPI compatible |
| Falta un wheel arm64 (el Dockerfile usa `--only-binary=:all:`) | Alto | uvicorn sin `[standard]`; `docker buildx build --platform linux/arm64` en la tarea 3 |
| El refactor de `ui/library.py` cambia algo visible en la web | Medio | `test_app.py` sin tocar sus aserciones, más `test_dashboard.py` con resultados fijados antes de mover el código |
| Con TLS el healthcheck marca el contenedor "unhealthy" | Alto: restart loops en algunos orquestadores | `healthcheck.py` en la tarea 10, probado con y sin TLS |
| Tres procesos (web, scheduler, API) sobre el mismo SQLite | Bajo | La API solo escribe en `api_tokens` (`last_used_at` como mucho cada 5 min) y `db.connect` ya usa busy timeout |
| Fechas guardadas sin zona horaria | Medio: la app muestra horas corridas | Serializador único en `api.py` que aplica el `TZ` del proceso; test con `TZ=America/New_York` |
| Streamlit con `server.sslCertFile` cambia el websocket a `wss` y algo del front falla | Medio | Prueba manual en la tarea 10 con un navegador real (aceptando el cert) |
| El rate limit en memoria no se comparte entre workers de uvicorn | Medio: el límite efectivo se multiplica | uvicorn con un solo worker (el default; el entrypoint no pasa `--workers`), escrito como `shortcut:` en el código |
| Hay que volver de 0.7 a 0.6 | Medio | La migración solo añade tablas, y `db.migrate()` ignora una base con `user_version` mayor; v0.6 arranca y no ve las tablas nuevas. Se prueba en la tarea 4 |
| `git` bloqueado por la licencia de Xcode en esta Mac | Bajo | `sudo xcodebuild -license` antes de empezar, para poder hacer commit por tarea |

## Open Questions

Ninguna bloqueante: las decisiones están en el spec. Las versiones exactas de fastapi, uvicorn, segno y httpx
se fijan en la tarea 2 y quedan escritas en `requirements*.txt`.
