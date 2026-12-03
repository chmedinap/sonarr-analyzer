# Changelog

## v0.9.1 (2026-12-03)

### Fixed
- ⚡ Once Sonarr has answered, a full analysis computes its results about 3× faster (0.42 s → 0.13 s for 700 series). Most of that time went into finding each series' primary codec, quality and resolution. The results are the same

## v0.9.0 (2026-12-03)

> Upgrading from v0.8 needs no manual steps.

### Added
- 🎬 The image can run the project's public demo: with `SONARR_ANALYZER_DEMO=1` it makes up an example library with a year of history at every start, signs every visitor in to one read-only account, and shows only the Dashboard, Analysis and History & forecast pages. It never connects to Sonarr and turns off the mobile API and the scheduler. **It is for the public demo only: never set it on your own server.** It refuses to start over a data folder that holds real data, and changes nothing in it

### Changed
- 🔄 History & forecast → Series trends opens on the series that grew most since the first analysis, instead of the first one in alphabetical order, which often had a flat line

## v0.8.2 (2026-11-30)

### Fixed
- 🔧 The Outliers table on the Dashboard and Analysis titled its value column "MB/min" even when the analysis had no runtimes and the values were MB per episode. It now reads "MB/ep" in that case

## v0.8.1 (2026-11-29)

### Fixed
- 🔧 The app now uses the project's logo (the same as the website's) everywhere: on the sign-in page, at the top left of the sidebar, and as the browser tab icon. Inside the app the brand was a small Material icon in a heading, and with the sidebar closed (on phones) there was no logo at all; now it stays in the page's top-left corner

## v0.8.0 (2026-11-29)

> Upgrading from v0.7 needs no manual steps. The metric strip on the Dashboard and Analysis now shows Runway, Free disk, Recoverable, Storage and Outliers; series and episode counts are in the Dashboard header.

### Changed
- 🔄 The Dashboard leads with the decision: the forecast line now reads "Disk full ≈ Apr 2029 · re-encoding → Aug 2032 (+41 mo)", and **Recoverable** says how many months re-encoding adds (*17 series · +41 mo runway*). The figure was only on the Analysis page before
- 🔄 The metric strip (Dashboard and Analysis) shows **Runway, Free disk, Recoverable, Storage and Outliers**, in that order. Series and episodes moved to the Dashboard header (*30 series · 1,960 episodes (+7)*), and a change of 0 no longer shows a "0" pill
- 🔄 **Free disk** names the other data on the library's disks (*6.27 TB other data*), and the forecast chart's line reads *Full at 5.45 TB*: the disk-full line is the free space plus today's library, so it was lower than the disks' total without saying why. The chart's axis now starts at 0
- 🔄 The Dashboard warns when its numbers may be out of date: the last scheduled analysis failed (with the reason), the latest analysis is older than two scheduled runs, or older than 30 days with no schedule
- 🔄 Outliers on the Dashboard show their kind (*Old codec* or *High bitrate*), so a high-bitrate series no longer looks like something to re-encode; candidate sizes and savings show their unit (GB)
- 🔄 "Run analysis" and "Run first analysis" on the Dashboard are now **New analysis**: they open the Analysis page, they don't start one. Schedules read *daily* / *weekly* / *every 6 h*

### Fixed
- 🔧 Dark theme: chart lines, savings, z-scores and codec colours used the light theme's colours (3.3:1 on the dark background); primary buttons had white text at 2.4:1 and now use #3a6fd1 (4.8:1)
- 🔧 Captions (sidebar section labels, page subtitles, the sign-in page) were 4.1–4.2:1, under the 4.5:1 small text needs; they now use the theme's muted colour at full opacity
- 🔧 On phones the sidebar opened over the page on every load, covering the Dashboard; it now starts closed on narrow screens
- 🔧 Section headings are h2 under the page's h1 (they were h3, skipping a level), at the same size; the "All N →" links sit next to their heading, where a table's toolbar no longer covers them on hover
- 🔧 The sidebar showed two dividers with nothing between them for an instance without analyses

## v0.7.2 (2026-11-28)

### Security
- 🔒 New usernames may only contain letters (any language), numbers, `.`, `_`, `-` and `@`, up to 64 characters. Usernames are shown to every user, and Markdown in one (e.g. `![x](https://…)`) made other users' browsers load an outside image when they opened Users, revealing their IP. Existing accounts keep their names, which are now shown literally
- 🔒 The mobile API sends `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` and `Cache-Control: no-store` on every response
- 🔒 `docker-compose.yml` caps container logs at 3 × 10 MB. They hold client IPs and the usernames of failed sign-ins, and Docker's default driver on Linux keeps them forever
- 🔒 Errors no longer show their traceback in the browser. Streamlit's default displayed file paths, source code and database errors to anyone, including visitors who weren't signed in (for example when `users.db` couldn't be opened). The page now shows a generic message; the full traceback is still in `docker logs`

### Fixed
- 🔧 The Mobile devices table in My profile showed a horizontal line instead of a title over its last column; it now reads "Actions", like the Instances and Users tables

## v0.7.1 (2026-11-27)

### Fixed
- 🔧 On every start, Streamlit asked `checkip.amazonaws.com` for the server's public IP and printed it in the logs as an "External URL". That was an undeclared request to a third party, and it made the logs look as if the app were exposed to the internet. The banner is now off; the logs show "Starting web app on port 8501 (http|https)" instead

## v0.7.0 (2026-11-27)

> Upgrading from v0.6 needs no manual steps: `users.db` gains two tables on first start. Map port **8502** if you will use the mobile apps.

### Added
- ➕ Mobile API for the upcoming iOS and Android apps: a read-only JSON API on port **8502** (a third process in the container, next to the web app and the scheduler) serving the Dashboard and the detail of a series from saved history. Turn it off with `SONARR_ANALYZER_API=0`
- ➕ Device sign-in: each phone gets its own token, by scanning a one-time QR code from **My profile → Add mobile device** (valid 5 minutes, works once) or with username and password. **My profile → Mobile devices** lists them with a Revoke button
- ➕ HTTPS without a reverse proxy: `SONARR_ANALYZER_TLS=self-signed` creates a certificate in `/app/data/tls` on first start and serves the web app and the API over HTTPS. Its SHA-256 fingerprint is printed in the logs and shown in My profile; the apps pin it. Extra names or IPs for it: `SONARR_ANALYZER_TLS_HOSTNAMES`
- ➕ `SONARR_ANALYZER_PUBLIC_URL`: the address the phones use (e.g. behind a reverse proxy), pre-filled in the QR dialog
- ➕ `FORWARDED_ALLOW_IPS`: the reverse proxy's IP, so the API's sign-in limit sees each client's real address

### Changed
- 🔄 The Docker healthcheck is now `python -m sonarr_analyzer.healthcheck`: it checks the web app and the API, over HTTPS when it is on. The old one-liner would mark an HTTPS container unhealthy
- 🔄 Changing a password signs out all of that user's mobile devices
- 🔄 Wrong passwords on a disabled account now count towards the lockout, like on any other account

### Security
- 🔒 Device tokens and pairing codes are stored only as SHA-256 hashes. The API never returns Sonarr URLs or API keys
- 🔒 The API sign-in and pairing endpoints allow 10 failures per IP in 10 minutes (429 after that), on top of the per-account lockout
- 🔒 The login lockout now holds against parallel attempts. Simultaneous wrong passwords all read the same failure count, so a burst of guesses was never locked out; now at most 5 are checked per lock
- 🔒 A wrong password no longer reveals that a disabled account exists ("User account is disabled" is only shown with the right password)
- 🔒 The sign-in form no longer shows internal error details; they go to the log
- 🔒 Requests to Sonarr no longer follow redirects. A redirect (e.g. to a login portal in front of Sonarr) would have sent the Sonarr API key to another host
- 🔒 A database error no longer shows the "Create the first account" page

### Removed
- ➖ Unused `metric_label`, `StorageTrend.date_free_space_runs_out` and `Overview.runway_gain_days`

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
