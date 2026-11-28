# Sonarr Analyzer Test Suite

This directory contains unit, integration and UI tests for Sonarr Analyzer.

## Test Coverage

### `test_auth.py`
Tests for user authentication and management:
- User creation and validation
- Password hashing with bcrypt
- Login authentication
- Password validation
- User deletion and enabling / disabling
- Login lockout and password checks

### `test_security.py`
Tests for token encryption and security:
- Master key generation and persistence
- Token encryption using Fernet
- Token decryption
- Multi-user token isolation
- Encrypted storage validation

### `test_storage.py`
Tests for historical data storage:
- Saving analysis results
- Loading historical data
- Date comparison functionality
- User data isolation
- Time series generation
- Data export to CSV

### `test_migrations.py`
Upgrades from real v0.3 / v0.4 database schemas:
- Multi-instance token table rebuild
- History and summary unique keys including the instance
- Removal of the read-only role

### `test_forecast.py`
Time-based storage trend: irregular spacing, R², capacity and runway estimates (with likely range), edge cases.

### `test_media.py`
Sonarr media metadata: codec name normalisation, runtime parsing, and which disks hold the library's root folders (including Windows paths).

### `test_overview.py`
The dashboard/sidebar overview built from saved history: empty instances, disk runway, runway gained by re-encoding, fast analyses not hiding savings.

### `test_analysis.py`
The Streamlit-free analysis pipeline: metrics, outlier detection, parallel fetching.

### `test_sonarr_client.py`
URL validation and HTTP error handling (mocked with `responses`).

### `test_scheduler.py`
Atomic schedule claiming (including concurrent claims), failure recording, background thread.

### `test_api.py`
The mobile API contract: sign-in, pairing and logout, per-IP rate limit, the instances, Dashboard and series endpoints, isolation between users, no NaN or secrets in any response, and dates with the server's offset. Responses are compared with the contract examples in `fixtures/api/*.json`, which the apps copy; `UPDATE_API_FIXTURES=1 pytest tests/test_api.py` regenerates them.

### `test_dashboard.py`
Which candidates, outliers and changes the Dashboard lists (shared by the web tables and the API), with the web tables' output pinned.

### `test_tls.py`
The self-signed certificate: key created 0600, kept across restarts, names (SAN) and a fingerprint equal to `openssl`'s.

### `test_healthcheck.py`
The container healthcheck over http and https, with and without the API.

### `test_app.py`
Streamlit `AppTest` tests driven through `st.navigation`: first run, login, every page (dashboard, analysis, history, scheduler, instances, users, profile), a full analysis against a mocked Sonarr, dialogs, logout and session invalidation.

### `test_integration.py`
Integration tests for complete workflows:
- User creation → token storage → analysis
- Data isolation between users
- Security validation
- Password change workflows

## Running Tests

Tests need **Python 3.12+** (see the main README for a Docker one-liner).

### Using pytest (Recommended)

Run all tests:
```bash
pytest -v
```

Run specific test file:
```bash
pytest tests/test_auth.py -v
```

Run one test class or test:
```bash
pytest tests/test_auth.py::TestUserManager -v
pytest tests/test_auth.py::TestUserManager::test_create_user -v
```

Run tests matching a name:
```bash
pytest -k forecast -v
```

Run with coverage:
```bash
pytest --cov=sonarr_analyzer --cov-report=html
```

Some modules use pytest fixtures (`tmp_path`, parametrize), so run the suite with pytest rather than `python -m unittest`.

## Test Requirements

Test dependencies are in `requirements-dev.txt`, which includes the runtime `requirements.txt` and adds:
- `pytest` - Testing framework
- `pytest-cov` - Coverage reporting
- `responses` - Mocked HTTP for the Sonarr client and UI tests

## Test Database Files

Every test runs from its own temporary directory (see `tests/conftest.py`), so database
files and keys created during a test never touch the repository.

## CI/CD Integration

`.github/workflows/ci.yml` runs pre-commit (black, isort, flake8 and file hygiene) and the
full test suite with coverage on every push and pull request, audits the runtime dependencies
with `pip-audit`, and builds the Docker image and checks that it passes its health check and
that the background scheduler process is running.

## Expected Results

All tests should pass. Run `pytest --collect-only -q` to list them.

## Test Philosophy

These tests follow best practices:
1. **Isolation**: Each test is independent and doesn't affect others
2. **Cleanup**: Test databases are created and destroyed for each test
3. **Coverage**: Tests cover both success and failure cases
4. **Security**: Special focus on authentication and encryption
5. **Integration**: End-to-end workflows are tested

## Troubleshooting

### Import Errors
If you encounter import errors, ensure you're running from the project root:
```bash
cd sonarr-analyzer
python -m pytest tests/
```

### Database Locked Errors
If you see "database is locked" errors, ensure no other processes are using the test databases.

### Coverage Reports
To generate HTML coverage reports:
```bash
pytest --cov=sonarr_analyzer --cov-report=html
# Open htmlcov/index.html in browser
```
