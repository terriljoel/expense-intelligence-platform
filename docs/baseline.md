# Quality baseline

Recorded: 2026-12-06 · Commit: `81f7701` (HEAD on `main`)

## Environment used

- Conda env `expense-intelligence`, Python 3.11.18 from conda-forge. CI and the
  Dockerfile also use Python 3.11.
- Dependencies installed with `pip install -r apps/api/requirements.txt`.
- Checks ran on a clean `git archive HEAD` export outside the repo. That export has
  no `.env`, so the tests could not reach any real database.
- The working tree had 26 modified files, all line-ending only: CRLF↔LF,
  `git diff --ignore-cr-at-eol` is empty. So HEAD is the logical baseline.

## Results

| Check | Command (from `apps/api`) | Result |
|---|---|---|
| Lint | `python -m ruff check .` | **Pass** (0 findings) |
| Format | `python -m ruff format --check .` | **51 files would be reformatted**, 92 OK. CI does not run this check. |
| Typecheck | `python -m mypy app` | **77 errors in 19 files**. CI does not run mypy. |
| Tests, no DB | `python -m pytest -q` | 117 tests: **56 passed**. 4 failed and 57 errored. |
| Tests, with DB | as CI: Postgres 16 + `alembic upgrade head` + `app.db.seed` | **Not run locally.** There is no Docker or Postgres on this Mac. |
| Container build | `docker build -f apps/api/Dockerfile .` | **Not run.** Docker is not installed. |
| Clone detection | `pylint --disable=all --enable=duplicate-code --min-similarity-lines=6 app` | 16 similar blocks, almost all SQLAlchemy model column boilerplate |

Why the 61 tests failed or errored: every one was a connection error,
`psycopg.OperationalError: connection to server at "127.0.0.1", port 1 failed`.
`DATABASE_URL` was deliberately pointed at an unreachable port. No test failed for
a reason unrelated to the database.

### mypy errors by file (top)

| File | Errors |
|---|---|
| app/services/dashboard.py | 29 |
| app/services/receipt.py | 10 |
| app/product_intelligence/providers/tavily.py | 9 |
| app/api/routes/products.py | 8 |
| app/services/maintenance.py | 5 |
| 14 other files | 1–3 each |

By error code: arg-type 25, attr-defined 24, assignment 8, union-attr 6,
var-annotated 5, other 9.

## Full DB-backed run (2026-12-06, Docker Desktop 29.10.1)

This run used the same steps as CI, against a throwaway `postgres:16-alpine` container
(PostgreSQL 16.16) on port 54329. The code was HEAD plus Task 1 (the test guard).

| Step | Result |
|---|---|
| `alembic upgrade head` | OK, up to `022_recurring_frequencies` |
| `python -m app.db.seed` | OK |
| `pytest -q` | **126 passed**, 0 failed: the original 117 plus 9 guard tests |
| `alembic current --check-heads` | `022_recurring_frequencies (head)` |
| `docker build -f apps/api/Dockerfile .` | OK. The image is **1.16 GB** (see audit D4). |

After Tier 0 tasks 1–3 (2026-12-07): `bash scripts/test-local.sh` gives **151 passed**. The new tests are the guard and the characterization tests for reset, recurring, dashboard and diagnostics. Ruff is clean, migrations are at head, and the image builds.

After task 5 (lock file): a fresh `pip install -r requirements.lock.txt -r requirements-dev.txt` passes `pip check`, and `bash scripts/test-local.sh` gives **151 passed**. The image is **934 MB** (was 1.16 GB) and contains no pytest, ruff or mypy. It has 82 API operations, the same as before.

`docs/CODE_SIMPLIFICATION_PLAN.md` claims "Pytest: 111 passing". That number is stale.
