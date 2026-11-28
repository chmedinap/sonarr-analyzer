# 📊 Sonarr Analyzer

[![Docker Hub](https://img.shields.io/docker/pulls/martitoci/sonarr-analyzer.svg)](https://hub.docker.com/r/martitoci/sonarr-analyzer)
[![Docker Image Size](https://img.shields.io/docker/image-size/martitoci/sonarr-analyzer/latest)](https://hub.docker.com/r/martitoci/sonarr-analyzer)
[![Python Version](https://img.shields.io/badge/python-3.12-blue)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green)](https://opensource.org/licenses/MIT)

A web application built with Streamlit for analyzing and monitoring your Sonarr library. Track episode file sizes, detect outliers, compare historical analyses, forecast storage growth, and manage multiple Sonarr instances — all from a single, multi-user interface with per-user data isolation and encrypted credential storage.

---

## 📋 Table of Contents

- [What's New in v0.7](#-whats-new-in-v07)
- [What's New in v0.6](#-whats-new-in-v06)
- [What's New in v0.5](#-whats-new-in-v05)
- [What's New in v0.4](#-whats-new-in-v04)
- [Prerequisites](#-prerequisites)
- [Quick Start](#-quick-start-with-docker)
- [Screenshots](#-screenshots)
- [Usage Guide](#-usage-guide)
- [Authentication Flow](#-authentication-flow)
- [Users](#-users)
- [User Management](#-user-management)
- [My Profile](#-my-profile)
- [Multi-Instance Support](#-multi-instance-support)
- [Token Security](#-token-security)
- [Mobile Apps](#-mobile-apps)
- [Running Your First Analysis](#-running-your-first-analysis)
- [Historical Data](#-using-historical-data)
- [Scheduled Analysis](#-scheduled-analysis)
- [Running Tests](#-running-tests)
- [Data Persistence](#-data-persistence)
- [Understanding the Results](#-understanding-the-results)
- [Configuration](#-configuration)
- [Docker Image Details](#-docker-image-details)
- [Troubleshooting](#-troubleshooting)
- [Use Cases](#-use-cases)
- [Building from Source](#-building-from-source)
- [Project Layout](#-project-layout)
- [Version History](#-version-history)
- [Contributing](#-contributing)
- [License](#-license)
- [Quick Commands Reference](#-quick-commands-reference)

---

## 🆕 What's New in v0.7

- **📱 Mobile API** — A read-only JSON API on port 8502 for the upcoming iOS and Android apps: the Dashboard and series details, from saved history
- **🔗 Pair a phone with a QR code** — **My profile → Add mobile device** shows a one-time code; each phone gets its own token, which you can revoke from **My profile → Mobile devices**
- **🔒 HTTPS without a reverse proxy** — `SONARR_ANALYZER_TLS=self-signed` generates a certificate and serves the web app and the API over HTTPS; the apps pin its fingerprint
- **🛡️ Sign-in hardening** — The lockout now holds against parallel guesses, disabled accounts are not revealed, and requests to Sonarr no longer follow redirects (which could leak its API key)

## 🆕 What's New in v0.6

- **🔧 v0.6.2: scheduler fixes** — Scheduled analyses with failed series are no longer saved as complete; deleting an instance removes its schedule; set `TZ` to see local times
- **🐳 v0.6.1: safer, smaller image** — The master encryption key is no longer made world-readable on container start, privileges are dropped with `setpriv` (nothing downloaded at build time), single-stage build, Streamlit 1.67 and Pillow 13 (clears new known vulnerabilities)
- **🖥️ Redesigned interface** — Denser "console" layout with no emoji: grouped navigation, an instance selector in the sidebar, a dashboard led by **disk runway** and **recoverable space**, savings-first analysis results, a forecast-first history page, and table-based instances, scheduler and users pages with dialogs. Light and dark themes follow your system (or Streamlit's settings menu)
- **📅 Runway with re-encoding** — How many months re-encoding the candidates would add before the disks fill up
- **🧾 More context per analysis** — Source (scheduled or manual, and by whom), duration, and the result of the last connection test per instance

## 🆕 What's New in v0.5

- **⏰ Background scheduler** — Scheduled analyses run in a dedicated process, even when nobody has the app open. Failures are shown on the Scheduler page and no longer retry on every click
- **👥 Single user type** — The read-only role is gone: every user manages their own instances, analyses and schedules. Users can be disabled and re-enabled
- **⚡ Faster analysis** — Episode files are fetched in parallel (8 requests by default; a 660-series library went from 91 s to 13 s), plus a **fast mode** that reads only series totals in one request (~1 s)
- **⏱️ Fairer outliers** — Outliers are measured in **MB per minute** when Sonarr reports runtimes, so long episodes are no longer flagged just for being long
- **🎞️ Real codecs** — Codec distribution uses Sonarr's media info (HEVC, H.264, AV1…), not the quality name
- **🎯 Re-encode candidates** — A conservative estimate of how much each H.264/older series would free if re-encoded to HEVC, based on your own HEVC/AV1 series
- **💽 Disk space** — Free space of the disks holding the library is recorded with each analysis and used by the forecast to estimate when it runs out
- **🔧 Upgrade fixes** — Databases from v0.3/v0.4 are migrated properly (saving multiple instances failed after upgrading from v0.3)
- **🔒 Session fixes** — Logging out or switching instance clears the previous results; deleted or disabled users are signed out on their next action
- **🛡️ Login protection** — Accounts lock for 5 minutes after 5 failed logins; other users can reset a password (which also unlocks the account)
- **🔮 Better forecast** — Trend computed on real dates (GB/month), with a likely-range band and an estimate of when a given capacity fills up
- **📦 Updated dependencies** — Python 3.12, Streamlit 1.65, pandas 3, Plotly 7; no known vulnerabilities at release (the v0.4 pins had 43)

> ⚠️ **Upgrading:** back up `/app/data` first. Former read-only users are **disabled** during the upgrade; re-enable them from **Users** if they should keep access.

## 🆕 What's New in v0.4

- **📊 Dashboard** — Overview with key metrics and comparisons from the last two analyses
- **🎬 Episode Breakdown** — Per-episode file detail within the current analysis result
- **📈 Storage Forecast** — Linear regression trend to project future storage needs
- **🎞️ Codec Distribution** — Historical view of storage usage grouped by quality profile
- **🏠 Multi-Instance Sonarr** — Manage multiple Sonarr servers per user with separate history
- **⏰ Scheduled Analysis** — Configure automatic analyses per instance (hourly/daily/weekly)
- **🔒 Profile & Password Change** — Each user can update their own password

---

## ✅ Prerequisites

Before you start, make sure you have:

- **Docker** v20.10+ installed ([Get Docker](https://docs.docker.com/get-docker/))
- **Docker Compose** v2.0+ (included with Docker Desktop)
- A running **Sonarr** instance with API access
- Your Sonarr **API key** (Settings → General → Security)

---

## 🚀 Quick Start with Docker

### Pull and Run (Recommended)

```bash
# Pull the latest image
docker pull martitoci/sonarr-analyzer:latest

# Run with persistent data
docker run -d \
  --name sonarr-analyzer \
  -p 8501:8501 \
  -p 8502:8502 \
  -e TZ=America/New_York \
  -v sonarr-data:/app/data \
  --restart unless-stopped \
  martitoci/sonarr-analyzer:latest
```

**Access the application:** http://localhost:8501

### Using Docker Compose

Save this as `docker-compose.yml` and run `docker compose up -d`:

```yaml
services:
  sonarr-analyzer:
    image: martitoci/sonarr-analyzer:latest
    container_name: sonarr-analyzer
    ports:
      - "8501:8501"
      - "8502:8502"  # mobile API; omit if you don't use the apps
    volumes:
      - sonarr-data:/app/data
    restart: unless-stopped

volumes:
  sonarr-data:
```

---

## 📸 Screenshots

> These screenshots show the v0.4 interface; the v0.6 redesign looks different (see [docs/design](docs/design/README.md)).

### Dashboard & Analysis
![Sonarr Analyzer Dashboard](images/image1.png)
*Main dashboard showing series analysis with file sizes, outliers, and detailed metrics*

### Historical Data & Trends
![Historical Data Analysis](images/image2.png)
*Historical data view with storage evolution, trends over time, and date comparisons*

---

## 📖 Usage Guide

### First Time Setup

1. **Start the container** (see Quick Start above)
2. **Open your browser:** http://localhost:8501
3. **Create the first account:**
   - On first launch you'll see the *Create the first account* screen
   - Enter a username (min 3 characters) and password (min 8 characters)
   - Click **Create account**
4. **Sign in** with your new credentials
5. **Configure Sonarr:**
   - Go to **Settings → Instances** in the sidebar
   - Add your first Sonarr instance (name, URL and API key)
   - Give it a name (e.g., `home`, `remote`)
6. **Pick the instance** in the sidebar's **Instance** selector and run your first analysis from **Library → Analysis**

---

## 🔐 Authentication Flow

### First Run (No Users Exist)
```
Start App → Create the first account → Sign in → Dashboard
```

### Subsequent Runs
```
Start App → Sign in → Dashboard
```

---

## 👤 Users

There is a single user type. Every user can run analyses, configure Sonarr instances and schedules, view history, and manage other users. Each user's instances, history and schedules are private to them.

---

## 👥 User Management

1. Go to **Settings → Users** in the sidebar
2. Click **Add user** and enter a username and password
3. View all users (created date, last login, status)
4. Per row: **Reset password**, **Disable** / **Enable**, or delete (you cannot disable or delete yourself, nor the last active user)

A disabled or deleted user is signed out on their next action. Deleting a user also removes their saved Sonarr instances and schedules, and — unless you tick *Keep their analysis history* — their history.

After **5 failed logins** in a row an account is locked for **5 minutes**. Resetting its password from **Users** unlocks it immediately.

---

## 🙍 My Profile

**Settings → My profile** lets each user change their own password (the current password is required) and manage their [mobile devices](#-mobile-apps): add one with a QR code, see when each was last used, and revoke it. Changing your password signs out all your devices.

---

## 🌐 Multi-Instance Support

Each user can add and manage multiple Sonarr instances independently.

### Adding an Instance

1. Go to **Settings → Instances**
2. Under **Add instance**, enter a **Name** (e.g., `home`, `4k`, `anime`), the **Sonarr URL** and the **API key**
3. Click **Test connection**, then **Save instance**

Each instance row shows its URL, the last 4 characters of the API key, the result of the last connection test and the date of its last analysis, with **Set active**, **Test**, edit and delete actions.

### Switching Instances

- Use the **Instance** selector at the top of the sidebar; it applies to every page
- All analyses, history, and schedules are stored separately per instance

### Deleting an Instance

- Click the delete icon on the instance's row and confirm in the dialog
- This removes the saved credentials; historical data is preserved

---

## 🔑 Token Security

- Each user's Sonarr URL and API key are encrypted with **Fernet** (AES-128-CBC with an HMAC-SHA256 integrity check) before being stored in SQLite
- A master encryption key is generated on first startup and stored in `/app/data/.master.key`
- Tokens are decrypted in-session only — never stored in plain text

> **What this protects against:** the master key lives in the same volume as `tokens.db`. Encryption protects the credentials if the database file alone leaks (e.g. a copied `tokens.db`), but **not** if someone gets the whole `/app/data` volume or its backups. Treat backups of `/app/data` as secrets.

### Restricting Sonarr Hosts

Any user can point the app at any URL, so the server will make requests on their behalf. On shared deployments, set `SONARR_ANALYZER_ALLOWED_HOSTS` (e.g. `sonarr,192.168.1.10:8989`) to only allow your Sonarr hosts.

### Best Practices

✅ Use strong passwords · Back up your data volume · Use HTTPS behind a reverse proxy  
❌ Don't share the master key · Don't expose port 8501 directly to the internet

---

## 📱 Mobile Apps

Native iOS and Android apps are in development. They read the same Dashboard as the web app (metrics, forecast, top candidates, outliers and changes, plus a series' detail) through the **mobile API** on port **8502**. They are read-only and never see your Sonarr URL or API key.

### Prepare the server

1. Map port 8502 (`-p 8502:8502`, or the line in `docker-compose.yml`).
2. Make the API reachable over **HTTPS** (the apps refuse plain HTTP), in one of two ways:
   - **Reverse proxy** (Caddy, Traefik, Nginx Proxy Manager…) with a public certificate: route `/api` to port 8502, set `SONARR_ANALYZER_PUBLIC_URL` to the proxy's address and `FORWARDED_ALLOW_IPS` to the proxy's IP.
   - **Self-signed certificate**: set `SONARR_ANALYZER_TLS=self-signed` (add your LAN name or IP with `SONARR_ANALYZER_TLS_HOSTNAMES`). The web app also moves to HTTPS; your browser will warn once about the certificate.

To use the apps away from home without opening ports, a VPN such as Tailscale or WireGuard works with either option.

### Pair a phone

- **QR code:** in **My profile → Add mobile device**, check the server address and scan the code with the app. The code is valid for 5 minutes and works once.
- **Address and password:** enter the server address and sign in. With a self-signed certificate the app shows its fingerprint first: compare it with the one in **My profile → Mobile devices** (also printed in the container logs).

Each phone gets its own token. Revoke it from **My profile → Mobile devices**; changing your password signs out all your devices.

---

## 📊 Running Your First Analysis

1. **Login** and pick an instance in the sidebar (see Instances)
2. **Go to Library → Analysis**
3. **Choose a mode:**
   - **Full** — fetches every episode file: codec, runtime, MB/minute, re-encode estimates and per-episode detail
   - **Fast** — reads only the series list (one request): totals and MB/episode. Good for frequent schedules that just track growth
4. **Options** (optional, in the *Options* popover): outlier metric (auto / MB per minute / MB per episode), Z-Score threshold, absolute threshold, parallel requests, timeout, "Save to history"
5. **Click Run analysis.** Progress is shown live; when done, one line summarises the run (series, files, duration, saved or not)
6. **Explore results across 4 tabs:**
   - **Savings & outliers** (default) — recoverable space, how much of it comes from outliers, how many months it adds to the disk runway, the **re-encode candidates** (downloadable as CSV) and every outlier with *why* it is large (old codec vs. high bitrate)
   - **Series** — all series with quality, codec, size, MB/minute and Z-Score, with search and filters
   - **Charts** — top series by the outlier metric and storage share by codec
   - **Episodes** — per-episode files with codec, runtime and MB/minute (right after a full analysis)

Without a fresh run, the page shows the latest saved analysis.

### Dashboard

**Library → Dashboard** gathers the essentials from saved history: series, episodes, storage, free disk, **runway** (when the library disks fill up at the current growth), **recoverable** space by re-encoding and outliers, each with the change since the previous analysis; the top re-encode candidates, outliers and changes; a small forecast; and the state of your schedules.

---

## 📈 Using Historical Data

Go to **Library → History & forecast**. Five tabs are available:

### Forecast (default)
When the library disks fill up (with a likely range), growth per month with the fit's R², free space now, and the date **with re-encoding**. The chart shows history, trend, likely range and capacity; enter a **custom capacity** to override Sonarr's disk data.

### All Analyses
Every saved analysis: date, mode, series, episodes, storage and its change, outliers and source (scheduled, or manual with the user). *Manage history* deletes one analysis, cleans up old ones or exports everything as CSV.

### Compare
Pick two analyses to see new, removed and grown series and the net storage change. Download as CSV.

### Series Trends
Total size, episode count and average size of one series over time.

### Codec & Quality
Storage by codec (HEVC, H.264, AV1…) or by quality over time. Codec data is recorded by full analyses from v0.5 on; fast analyses are skipped.

The forecast is a linear trend of library size over real time (GB/month) with a likely-range band. With disk data from Sonarr, it estimates when the free space of the library's disks runs out.

---

## ⏰ Scheduled Analysis

Scheduled analyses run in the background. The Docker image starts a dedicated scheduler process next to the web UI, so schedules fire even when nobody has the app open (when running `streamlit run app.py` directly, a scheduler thread starts with the first page load instead).

### Configuring a Schedule

1. Go to **Automation → Scheduler**
2. Under **Add schedule**, pick the instance, a frequency (**1 h**, **6 h**, **12 h**, **1 d**, **2 d**, **3 d** or **7 d**) and a mode (full or fast)
3. Click **Add**
4. Each schedule is a card: change its frequency or mode in place (saved immediately), **Run now**, **Pause** / **Resume**, or delete it. The scheduler checks for due schedules every minute

### Notes

- Each instance has its own schedule
- Results are saved to history automatically
- Each card shows the next run and the last run with its result and duration (and the error, if it failed)
- A failed run waits for the next period instead of retrying immediately

---

## 🧪 Running Tests

```bash
# Install runtime + test dependencies
pip install -r requirements-dev.txt

# Run all tests
pytest -v

# Run with coverage
pytest --cov=sonarr_analyzer --cov-report=html
```

Requires **Python 3.12+** (NumPy 2.5 and pandas 3 need it). To run them in the same environment as the image:

```bash
docker run --rm -v "$PWD":/src -w /src python:3.12-slim \
  sh -c "pip install -q -r requirements-dev.txt && pytest -q"
```

**Coverage includes:** Authentication, token encryption, storage operations, schema migrations from v0.3/v0.4, the analysis pipeline, media metadata (codecs, runtimes, disks), the forecast and dashboard overview, the Sonarr client, the scheduler, and UI tests for every page (Streamlit `AppTest`). See [tests/README.md](tests/README.md).

---

## 💾 Data Persistence

### Files Stored in `/app/data`

| File | Purpose | Encrypted |
|------|---------|-----------|
| `users.db` | User accounts and hashed passwords | Passwords bcrypt-hashed |
| `tokens.db` | Per-user, per-instance Sonarr credentials | ✅ Fernet encrypted |
| `.master.key` | Master encryption key | Keep this safe! |
| `sonarr_history.db` | Historical analyses, per-series savings and schedules | No |
| `tls/cert.pem`, `tls/key.pem` | Self-signed HTTPS certificate (only with `SONARR_ANALYZER_TLS=self-signed`) | Key readable only by the app |

### Backup

```bash
# Backup named volume
docker run --rm \
  -v sonarr-data:/data \
  -v $(pwd):/backup \
  alpine tar czf /backup/sonarr-backup.tar.gz -C /data .

# Restore
docker run --rm \
  -v sonarr-data:/data \
  -v $(pwd):/backup \
  alpine tar xzf /backup/sonarr-backup.tar.gz -C /data
```

### Bind Mount (Host Directory)

```bash
mkdir -p ./sonarr-data
# Linux/macOS: fix ownership for UID 1000 (container user)
sudo chown -R 1000:1000 ./sonarr-data

docker run -d \
  --name sonarr-analyzer \
  -p 8501:8501 \
  -v $(pwd)/sonarr-data:/app/data \
  martitoci/sonarr-analyzer:latest
```

---

## 📊 Understanding the Results

### Metrics Explained

| Metric | Description |
|--------|-------------|
| Episodes | Number of downloaded episode files |
| Total Size (GB) | Combined size of all episodes |
| Avg Size (MB) | Average file size per episode |
| MB/min | Size per minute of runtime — fair to long episodes (full mode) |
| Codec | Most common video codec of the series' files (HEVC, H.264, AV1…) |
| Z-Score | Deviation of the outlier metric from the library mean |
| Outlier | Yes if Z-Score exceeds the configured threshold (default 2.0) |

### Outlier Metric

By default outliers are measured in **MB per minute** when most series report runtimes, otherwise in **MB per episode**. Per minute, a 60-minute drama is compared fairly with a 22-minute sitcom: on a real 660-series library, a third of the "outliers" by MB/episode were simply long episodes.

### Re-encode Estimates

For each series in **H.264 or an older codec**, the estimated size after re-encoding to HEVC is the larger of:

- the **upper quartile** (75th percentile) MB/minute of your own HEVC/AV1 series at the same resolution, and
- **half the current size** (HEVC rarely saves more than ~50% at similar quality).

Series already in HEVC/AV1 are not counted: if they are large, it is because of a high bitrate (e.g. a Bluray source), and shrinking them would cost quality. Treat the result as an order of magnitude, not a promise.

### Z-Score Interpretation

```
Z-Score = (Value − Mean) / Std Deviation
```

| Z-Score | Status | Suggested Action |
|---------|--------|-----------------|
| 0 – 1 | Normal ✅ | No action needed |
| 1 – 2 | Slightly high ⚠️ | Monitor |
| > 2 | Outlier 🚨 | Review and consider re-encoding |
| > 3 | Extreme 🔥 | High priority |

---

## 🔧 Configuration

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `STREAMLIT_SERVER_PORT` | `8501` | Web interface port |
| `STREAMLIT_SERVER_ADDRESS` | `0.0.0.0` | Bind address |
| `STREAMLIT_SERVER_HEADLESS` | `true` | Headless mode |
| `STREAMLIT_BROWSER_GATHER_USAGE_STATS` | `false` | Disable telemetry |
| `SONARR_ANALYZER_DATA_DIR` | `data` (`/app/data` in Docker) | Where databases and the master key are stored |
| `SONARR_ANALYZER_SCHEDULER_POLL` | `60` | Seconds between checks for due schedules |
| `SONARR_ANALYZER_SCHEDULER` | `1` | Set to `0` to disable the in-app scheduler thread (the Docker entrypoint does this because it runs a dedicated process) |
| `SONARR_ANALYZER_ALLOWED_HOSTS` | *(empty: any host)* | Comma-separated Sonarr hosts (`host` or `host:port`) the app may connect to |
| `SONARR_ANALYZER_API` | `1` | Set to `0` to not run the mobile API (port 8502) |
| `SONARR_ANALYZER_TLS` | `none` | `self-signed` serves the web app and the API over HTTPS with a generated certificate |
| `SONARR_ANALYZER_TLS_HOSTNAMES` | *(empty)* | Extra names or IPs for the self-signed certificate, comma-separated (e.g. `nas.local,192.168.1.10`) |
| `SONARR_ANALYZER_PUBLIC_URL` | *(empty)* | The API address the phones use, pre-filled in the QR dialog (e.g. `https://sonarr-analyzer.example.com`) |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | IPs of reverse proxies the API trusts for the client address (read by uvicorn). Set it to your proxy's IP; never `*` if port 8502 is exposed |
| `LOG_LEVEL` | `INFO` | Python logging level |
| `TZ` | `UTC` | Time zone for dates in the UI, logs and schedules (e.g. `America/New_York`) |

### Custom Port

```bash
docker run -d --name sonarr-analyzer -p 9000:8501 \
  -v sonarr-data:/app/data \
  martitoci/sonarr-analyzer:latest
# Access at http://localhost:9000
```

---

## 🐳 Docker Image Details

- **Base Image:** python:3.12-slim-trixie
- **Processes:** Streamlit web UI + dedicated scheduler process (restarted automatically if it exits)
- **Read-only root filesystem:** supported (`read_only: true` with a `/tmp` tmpfs, as in `docker-compose.yml`)
- **Architecture:** linux/amd64, linux/arm64
- **User:** Non-root (UID 1000, appuser)
- **Health Check:** Built-in Python-based check (no curl required)
- **Privilege Drop:** `setpriv` (util-linux, already in the base image)

### Tags

| Tag | Description |
|-----|-------------|
| `latest` | Latest published release |
| `vX.Y.Z` | A specific release (e.g. `v0.7.0`) |

Published: `v0.7.0` (= `latest`), `v0.6.2`, `v0.6.1` and `v0.4.1` (last build of the old v0.4 code, before the v0.5 rewrite).

```bash
docker pull martitoci/sonarr-analyzer:latest
docker pull martitoci/sonarr-analyzer:v0.7.0
```

---

## 🔍 Troubleshooting

### Cannot Login

- Verify credentials (case-sensitive)
- "Too many failed attempts": the account is locked for 5 minutes, or another user can reset its password from **Users**
- "User account is disabled": another user can re-enable it from **Users** (read-only users from v0.4 are disabled on upgrade)
- Check logs: `docker logs sonarr-analyzer`
- To reset all user accounts (tokens and history preserved):
  ```bash
  docker exec sonarr-analyzer rm /app/data/users.db
  docker restart sonarr-analyzer
  ```

### Database Permission Error (Bind Mounts)

```bash
# Fix ownership on the host
sudo chown -R 1000:1000 /path/to/your/data
```

The entrypoint script attempts to fix this automatically when the container runs as root. For persistent issues, switch to a named volume. Background: [docs/history/bind-mount-permissions.md](docs/history/bind-mount-permissions.md).

### Cannot Connect to Sonarr

- Use the full URL including protocol: `http://192.168.1.10:8989`
- Use the host's LAN IP or container name, not `localhost`
- Verify the API key in Sonarr → Settings → General → Security

### Database Locked

```bash
docker restart sonarr-analyzer
```

### Master Key Lost

All encrypted tokens become unrecoverable — users must re-enter their Sonarr credentials. **Always back up `/app/data`.**

---

## 📈 Use Cases

**Monthly Storage Audit:** Run on the 1st of each month, compare with the previous run to identify growth outliers.

**Pre/Post Re-encoding:** Run before and after re-encoding high-Z-score series to measure savings.

**Multi-Server Monitoring:** Each team member or household user manages their own Sonarr instance credentials and sees only their own history.

**Proactive Planning:** Use the disk runway on the Dashboard and the Forecast tab in History to know when to add drives before you run out of space.

---

## 🛠️ Building from Source

```bash
git clone https://github.com/chmedinap/sonarr-analyzer.git
cd sonarr-analyzer

docker build -t sonarr-analyzer:local .

docker run -d \
  --name sonarr-analyzer \
  -p 8501:8501 \
  -v sonarr-data:/app/data \
  sonarr-analyzer:local
```

### Running Without Docker

```bash
pip install -r requirements.txt   # Python 3.12+
streamlit run app.py
```

Data goes to `./data` (override with `SONARR_ANALYZER_DATA_DIR`); scheduled analyses run in a thread inside the app.

---

## 🗂️ Project Layout

```
app.py                      # Streamlit shell: navigation, sidebar, sign-in gating
sonarr_analyzer/
  analysis.py               # Streamlit-free analysis pipeline (metrics, outliers, re-encode estimates)
  sonarr_client.py          # Sonarr API client (URL validation, retries, parallel fetching)
  media.py                  # Codec names, runtimes and disk usage from Sonarr media info
  forecast.py               # Storage trend, R², disk runway
  overview.py               # Dashboard/sidebar numbers built from saved history
  storage.py, db.py         # History database and schema migrations
  auth.py, security.py      # Users (bcrypt, lockout) and encrypted Sonarr credentials
  scheduler.py              # Scheduled analyses (thread or `python -m sonarr_analyzer.scheduler`)
  dashboard.py              # Which candidates, outliers and changes the Dashboard lists (web and API)
  api.py                    # Mobile API (FastAPI, port 8502)
  tls.py, healthcheck.py    # Self-signed certificate and the container healthcheck
  config.py                 # Environment variables
  ui/                       # Shared components, session state and one module per page
tests/                      # pytest suite (see tests/README.md)
docs/design/                # UI design reference (direction C, "dense console")
docs/history/               # Notes on past Docker issues
.streamlit/config.toml      # Light and dark theme
```

---

## 📝 Version History

See [CHANGELOG.md](CHANGELOG.md).

---

## 🤝 Contributing

1. Fork the repository
2. Create a feature branch
3. Install the dev tools: `pip install -r requirements-dev.txt && pre-commit install`
4. Add tests for new features
5. Run `pytest` and verify all pass (CI also runs pre-commit, `pip-audit` and a Docker smoke test)
6. Submit a pull request

---

## 📄 License

MIT License — see [LICENSE](LICENSE) for details.

---

## 📞 Support

- 🐳 **Docker Hub:** https://hub.docker.com/r/martitoci/sonarr-analyzer
- 📧 **Issues:** https://github.com/chmedinap/sonarr-analyzer/issues
- 💬 **Discussions:** https://github.com/chmedinap/sonarr-analyzer/discussions

---

## ⚡ Quick Commands Reference

```bash
# Pull latest image
docker pull martitoci/sonarr-analyzer:latest

# Run with persistent data
docker run -d --name sonarr-analyzer -p 8501:8501 \
  -v sonarr-data:/app/data --restart unless-stopped \
  martitoci/sonarr-analyzer:latest

# View logs
docker logs -f sonarr-analyzer

# Stop / remove
docker stop sonarr-analyzer
docker rm sonarr-analyzer

# Backup data volume
docker run --rm -v sonarr-data:/data -v $(pwd):/backup \
  alpine tar czf /backup/sonarr-backup.tar.gz -C /data .

# Update to latest
docker pull martitoci/sonarr-analyzer:latest
docker stop sonarr-analyzer && docker rm sonarr-analyzer
docker run -d --name sonarr-analyzer -p 8501:8501 \
  -v sonarr-data:/app/data --restart unless-stopped \
  martitoci/sonarr-analyzer:latest
```

---

**Made with ❤️ for the Sonarr community**
