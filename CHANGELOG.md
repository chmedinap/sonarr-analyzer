# Changelog

## v0.6.2 (2026-11-25)

### Fixed
- 🔧 A scheduled analysis where some series failed to load was saved as complete, showing a fake storage drop on the dashboard and skewing the forecast; it is now reported as an error and not saved
- 🔧 Deleting an instance left its schedule behind, failing with "No token found" on every run; the schedule is now deleted with it
- 🔧 Schedules of deactivated or deleted users kept running
- 🔧 The master key file was briefly created world-readable before being restricted, and the web app and the scheduler could both create it on first start; it is now created once, with mode 0600

### Changed
- 🔄 `TZ` documented and set in `docker-compose.yml` (the image runs in UTC by default)
- ➖ Removed unused `TokenManager.has_token` / `has_any_token`

## v0.6.1 (2026-11-25)

### Fixed
- 🔧 The container entrypoint ran `chmod -R go+rX` on `/app/data` at every start, which made `.master.key` (the key that encrypts Sonarr API keys) readable by every user in the container; only ownership is fixed now
- 🔧 Known vulnerabilities in Pillow 12 (pulled in by Streamlit): Streamlit 1.67, Pillow 13, pandas 3.1, NumPy 2.5.4, pyarrow 26

### Changed
- 🔄 Privileges are dropped with `setpriv` from the base image instead of downloading gosu and verifying it against a GPG keyserver at build time (a frequent cause of failed builds)
- 🔄 Single-stage Docker build; added `.dockerignore` so `data/`, keys and `.git` never reach the build context
- 🔄 `docker-compose.yml` no longer repeats environment variables the image already sets

## v0.6.0 (2026-10-18)

### Added
- ➕ Redesigned UI (design reference in `docs/design`): grouped sidebar navigation with the instance selector and a "last analysis" summary; dashboard with a 7-metric strip (incl. disk runway and recoverable space), top candidates / outliers / changes, mini forecast and schedules; analysis run panel with live progress and a single result line, savings-first tabs; forecast-first history with R² and runway range; Instances, Scheduler and Users as tables/cards with dialogs
- ➕ Light and dark theme in `.streamlit/config.toml`
- ➕ Runway "with re-encoding": the disk-full date if the candidates were re-encoded
- ➕ Analyses record their source (scheduled / manual and user), duration, recoverable space and candidate count; per-series savings are kept in history, so the dashboard needs no live analysis
- ➕ Instances remember the result of their last connection test
- ➕ The Analysis page shows the latest saved analysis when there is no fresh run

### Changed
- 🔄 No emoji in the interface or in Sonarr error messages
- 🔄 Schedules are edited in place (frequency and mode), and created from an "Add schedule" panel


## v0.5.0 (2026-10-18)

> ⚠️ **Before upgrading, back up `/app/data`.** Databases are migrated automatically on first start. Former read-only users are **disabled** during the upgrade; re-enable them from 👥 User Management if they should keep access.

### Added
- ➕ Outliers measured in MB per minute when runtimes are available (fair to long episodes); MB per episode remains available
- ➕ Real codec distribution from Sonarr media info (x265/h265 → HEVC, x264/h264 → H.264, AV1…), in analysis charts, table filters and history
- ➕ Re-encode candidates: conservative per-series estimate of what re-encoding H.264/older codecs to HEVC would free, with CSV export
- ➕ Fast analysis mode: series totals from one request (~1 s instead of ~13 s on 23k files); also selectable per schedule
- ➕ Free space of the disks holding the library is recorded with each analysis, shown on the dashboard and used by the forecast
- ➕ Background scheduler in a dedicated process: schedules run even when nobody has the app open, show their last result and error, and can be paused, resumed or run now. New 1 h frequency
- ➕ Parallel episode-file fetching (8 requests by default), with retries and backoff for transient Sonarr errors
- ➕ Login lockout: 5 failed attempts lock the account for 5 minutes
- ➕ User Management: disable / enable users, reset another user's password (also unlocks the account)
- ➕ Storage forecast based on real dates: GB/month trend, likely-range band, and an estimate of when a given capacity fills up
- ➕ `SONARR_ANALYZER_ALLOWED_HOSTS` to restrict which hosts the app may connect to
- ➕ Docker image supports a read-only root filesystem (enabled in `docker-compose.yml`)
- ➕ CI: pre-commit, tests, `pip-audit` and a Docker smoke test on every push and pull request

### Changed
- ➖ Removed the read-only role: every user manages their own instances, history and schedules
- 🔄 Python 3.12 (base image `python:3.12-slim-trixie`), Streamlit 1.65, pandas 3, NumPy 2.5, Plotly 7, cryptography 50, bcrypt 5. The previous pins had 43 known vulnerabilities; the new ones have none at release
- 🔄 Removed unused `matplotlib` and `seaborn`; test tools moved to `requirements-dev.txt` and are no longer in the image
- 🔄 Streamlit CORS and XSRF protection back at their secure defaults
- 🔄 Sonarr URLs are validated and normalised when saved; instance names are limited to letters, numbers, spaces, `-` and `_`
- 🔄 Deleting a user also deletes their saved instances and schedules (and, optionally, their history)
- 🔄 History CSV export is built in memory instead of writing a file into the container
- 🔄 Code split into the `sonarr_analyzer` package with versioned schema migrations

### Fixed
- 🔧 Docker image failed to start when built from source (unpinned `pyarrow` required NumPy 2)
- 🔧 Upgrading from v0.3 broke saving Sonarr instances ("ON CONFLICT clause does not match any PRIMARY KEY or UNIQUE constraint")
- 🔧 Two instances analysed in the same second collided in history after upgrading from v0.3
- 🔧 The passive scheduler ran other users' analyses inside your session, blocked page loads and retried failing schedules on every click
- 🔧 Logging out or switching instance kept showing the previous results
- 🔧 Deleted or disabled users stayed logged in
- 🔧 Storage-change colours were inconsistent between pages (growth red, savings green everywhere now)
- 🔧 The response-size limit for Sonarr requests had no effect; it is now enforced while reading
- 🔧 Forecast treated analyses as evenly spaced in time
- 🔧 Confirming deletion of one analysis could delete a different date
- 🔧 A URL like `http://` was accepted as valid
- 🔧 Changing your password updated your "last login" time

## v0.4.1 (2026-11-24)
Maintenance build of the v0.4 code, published separately; not part of the v0.5+ line, which already fixed the same issues.
- 🔧 Scheduled analyses claimed atomically; read-only users could not see any data; deleted users stayed logged in
- 🔄 Python 3.12, current dependencies, `setpriv`, master key kept private

## v0.4.0
- ➕ Dashboard with key metrics and last-analysis comparison
- ➕ Episode breakdown tab in analysis results
- ➕ Storage forecast (linear regression) in historical view
- ➕ Codec/quality distribution chart in historical view
- ➕ Multi-instance Sonarr support (separate history per instance)
- ➕ Passive scheduler (hourly → weekly, per instance)
- ➕ Profile page with password change
- 🔧 Fixed `@st.cache_data` incompatibility with progress UI
- 🔧 Fixed `requests.Session` resource leak
- 🔧 Fixed `rowcount` capturing wrong table in delete operations
- 🔧 Schema migrations for existing databases (no data loss on upgrade)

## v0.3.0
- ➕ User authentication with bcrypt
- ➕ Role-based access control (admin / read-only)
- ➕ Per-user encrypted token storage (Fernet)
- ➕ First-run admin creation flow
- ➕ User management (admin only)
- ➕ 60+ comprehensive unit tests

## v0.2.0
- ➕ Credential encryption (Fernet: AES-128-CBC + HMAC-SHA256; earlier notes described it as AES-256)
- ➕ SQLite historical database
- ➕ Date comparison feature
- ➕ Trend visualizations

## v0.1.0
- Initial release: current analysis, Z-score detection, outlier identification
