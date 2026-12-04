# 📊 Sonarr Analyzer

[![Docker Hub](https://img.shields.io/docker/pulls/martitoci/sonarr-analyzer.svg)](https://hub.docker.com/r/martitoci/sonarr-analyzer)
[![Docker Image Size](https://img.shields.io/docker/image-size/martitoci/sonarr-analyzer/latest)](https://hub.docker.com/r/martitoci/sonarr-analyzer)
[![Python Version](https://img.shields.io/badge/python-3.12-blue)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green)](https://opensource.org/licenses/MIT)

A self-hosted web app that analyses your [Sonarr](https://sonarr.tv) library. It finds oversized series, estimates how much re-encoding to HEVC would free, keeps a history of every analysis and forecasts when your disks fill up. Several users can share one install, each with their own Sonarr instances, history and schedules, and Sonarr API keys are stored encrypted.

**📖 Documentation: [sonarr-analyzer.dev](https://sonarr-analyzer.dev/)**

**▶️ Demo: [demo.sonarr-analyzer.dev](https://demo.sonarr-analyzer.dev/)**

## Quick start

```bash
docker run -d \
  --name sonarr-analyzer \
  -p 8501:8501 \
  -e TZ=America/New_York \
  -v sonarr-data:/app/data \
  --restart unless-stopped \
  martitoci/sonarr-analyzer:latest
```

Open http://localhost:8501, create the first account, add your Sonarr instance in **Settings → Instances** and run an analysis from **Library → Analysis**. The [quick start guide](https://sonarr-analyzer.dev/docs/quick-start/) walks through it.

With Docker Compose, the [`docker-compose.yml`](docker-compose.yml) in this repo adds a health check, a read-only root filesystem and resource limits.

> ⚠️ **Don't publish the ports on a server with a public IP.** Docker bypasses host firewalls such as ufw. Use a reverse proxy or a VPN instead: see [Security](https://sonarr-analyzer.dev/docs/security/).

## Features

- **Analysis:** size per episode and per minute, codecs, outliers by Z-score, and re-encode candidates with an estimate of the space they'd free. Full or fast mode.
- **History & forecast:** every analysis saved, comparisons between dates, per-series trends, and the date the disks fill up, with a likely range.
- **Scheduler:** background analyses per instance, every 1 h to 7 days.
- **Multi-user and multi-instance:** private instances, history and schedules per user; bcrypt passwords and login lockout.
- **Mobile API** *(0.7.0)*: a read-only JSON API on port 8502, with device sign-in by QR code and optional built-in HTTPS, for the **upcoming iOS and Android apps (in development)**. See [Mobile apps](https://sonarr-analyzer.dev/docs/mobile-app/) and the [API reference](https://sonarr-analyzer.dev/docs/api/).

## Documentation

| | |
|---|---|
| Setting up | [Installation](https://sonarr-analyzer.dev/docs/installation/) · [Environment variables](https://sonarr-analyzer.dev/docs/configuration/) · [Upgrading](https://sonarr-analyzer.dev/docs/upgrading/) · [Data & backups](https://sonarr-analyzer.dev/docs/data/) |
| Using it | [Dashboard](https://sonarr-analyzer.dev/docs/dashboard/) · [Running an analysis](https://sonarr-analyzer.dev/docs/analysis/) · [Understanding the results](https://sonarr-analyzer.dev/docs/results/) · [History & forecast](https://sonarr-analyzer.dev/docs/history/) · [Scheduler](https://sonarr-analyzer.dev/docs/scheduler/) |
| Mobile | [Mobile apps](https://sonarr-analyzer.dev/docs/mobile-app/) · [Mobile API](https://sonarr-analyzer.dev/docs/api/) |
| Safety | [Security](https://sonarr-analyzer.dev/docs/security/) · [Privacy](https://sonarr-analyzer.dev/docs/privacy/) |
| Help | [Troubleshooting](https://sonarr-analyzer.dev/docs/troubleshooting/) · [FAQ](https://sonarr-analyzer.dev/docs/faq/) · [Release notes](https://sonarr-analyzer.dev/docs/release-notes/) |

## Development

Python 3.12, Streamlit 1.67, pandas 3, Plotly 7 and FastAPI. Run the tests in the same environment as the image:

```bash
docker run --rm -v "$PWD":/src -w /src python:3.12-slim \
  sh -c "pip install -q -r requirements-dev.txt && pytest -q"
```

Or locally, with Python 3.12+: `pip install -r requirements-dev.txt && pre-commit install && pytest`. The suite is described in [tests/README.md](tests/README.md).

```
app.py              # Streamlit shell: navigation, sidebar, sign-in gating
sonarr_analyzer/    # Analysis, storage, auth, scheduler, mobile API (api.py), TLS, one module per UI page
tests/              # pytest suite; fixtures/api/ holds the API contract examples the apps use
docs/design/        # UI design reference
```

The [development guide](https://sonarr-analyzer.dev/docs/development/) covers the layout, running the mobile API locally, the API contract fixtures and building the image.

**Contributing:** fork, branch, add tests, run `pytest` (CI also runs pre-commit, `pip-audit` and a Docker smoke test), and open a pull request.

## Changes, support and license

- Changes: [CHANGELOG.md](CHANGELOG.md) · How releases are cut: [RELEASING.md](RELEASING.md)
- Issues: [GitHub Issues](https://github.com/chmedinap/sonarr-analyzer/issues) · Questions: [Discussions](https://github.com/chmedinap/sonarr-analyzer/discussions)
- Image: [martitoci/sonarr-analyzer](https://hub.docker.com/r/martitoci/sonarr-analyzer) on Docker Hub, for linux/amd64 and linux/arm64
- License: MIT, see [LICENSE](LICENSE). An independent project, not affiliated with Sonarr.
