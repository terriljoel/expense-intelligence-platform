# AGENTS.md: Expense Intelligence Platform

## Project
- Purpose: a household income and expense tracker. It captures receipts with OCR, keeps a review/approval workflow, reconciles payments, and adds product intelligence.
- Current behaviour spec: `specs/current/spec.md` (not written yet; see `docs/audit.md`).
- Baseline and audit: `docs/baseline.md`, `docs/audit.md`. Do not regress against the baseline.

## Stack (pinned)
- Python 3.11 (Dockerfile and CI). The local env is conda `expense-intelligence`, created from conda-forge.
- FastAPI 0.139.2 · SQLAlchemy 2.0.51 · Alembic 1.18.5 · psycopg 3.3.4 · pydantic-settings 2.14.2 · PostgreSQL 18 (CI, tests and production; local-dev `docker-compose.yml` is still 16)
- Packages: pip. `apps/api/requirements.txt` holds the runtime direct deps (exact pins, hand-edited). `requirements-dev.txt` holds the test, lint and doc tools. `requirements.lock.txt` is the **generated** full runtime set used by Docker and CI; never hand-edit it.
- Frontend: plain JS and CSS in `apps/api/app/static`. There is no Node toolchain.

## Commands (run from `apps/api`, inside `conda activate expense-intelligence`)
- Install: `python -m pip install -r requirements.lock.txt -r requirements-dev.txt`
- Update the lock file, after changing `requirements.txt`. Run in a throwaway venv so nothing global is touched:
  `python -m venv /tmp/lockenv && /tmp/lockenv/bin/pip install -r requirements.txt && /tmp/lockenv/bin/pip freeze --exclude-editable` → replace the pins in `requirements.lock.txt`, keeping its header. Then run `bash scripts/test-local.sh`.
- **All CI checks locally (Docker):** `bash scripts/test-local.sh` from the repo root, run inside the conda env. It uses a throwaway Postgres on port 54329 and runs migrate, seed, ruff, pytest, the head check and the image build.
- Tests: `python -m pytest -q`. Requires Postgres with `alembic upgrade head` and `python -m app.db.seed` already applied. See the warning under Gotchas.
- One file: `python -m pytest -q tests/test_receipts.py`
- Lint: `python -m ruff check .` (in CI)
- Format check: `python -m ruff format --check .` (not in CI; 51 files are currently unformatted)
- Typecheck: `python -m mypy app` (not in CI; 77 errors in the baseline)
- Duplicate check: `pylint --disable=all --enable=duplicate-code --min-similarity-lines=6 app` (pylint is not a project dependency; install it in a throwaway env)
- Migrations: `python -m alembic upgrade head`. Add new revisions in `alembic/versions/` only.
- Run: `python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000`

## Architecture
- `app/api/routes/`: thin HTTP layer. It maps service exceptions to `HTTPException`.
- `app/services/`: business logic and all DB access. New DB access goes here, not in routes.
- `app/models/` (SQLAlchemy) · `app/schemas/` (Pydantic) · `app/core/config.py` (the single `Settings`)
- `app/product_intelligence/`: providers, rankers, LangGraph orchestration. Its HTTP goes through `product_intelligence/http.py` (urllib).
- `app/integrations/azure/`: Blob storage and Document Intelligence.

## Preferred helpers (use these; do not add another)
- Owner/admin authorization, all in `app/api/dependencies.py`: the `require_household_admin` dependency (403 otherwise), the `is_household_admin(principal)` predicate, and `payment_scope_user_id(principal)` for "owner/admin sees all, a member sees only their own". Don't re-implement the owner check in routes.
- Current user and household: `get_current_principal` → `CurrentPrincipal`.
- Session cookie flags: `session_cookie_secure(request, settings)`. Client scheme: `request_scheme(request)`. Both are in `app/api/dependencies.py`.
- Text normalization, all in `app/services/text_normalization.py`: `normalize_text` for fuzzy comparison (strips punctuation; products, receipt items); `normalize_label` for stored identity keys that keep punctuation (merchant name/address). They differ on purpose: merchant keys are persisted and unique, so don't switch them. `duplicate_receipt.normalize_receipt_number` (a-z0-9 only) is a third, separate key.
- Email and currency-code normalisation in schemas: `app/schemas/validators.py` (`normalize_email`, `normalize_currency_code`), called from `field_validator`s.
- Token hashing and password hashing: `hash_token` and the `password_hash` instance in `app/services/auth.py`. Don't create another `PasswordHash` in app code.
- Member password reset (global admin): `reset_member_password` in `app/services/household.py`.
- Audit trail: `record_audit_event`, as used in `app/services/receipt.py`.
- Not-found errors: raise and catch the exception defined in the owning service module (`MerchantNotFoundError` in `merchant`, `ReceiptItemNotFoundError` in `receipt`, `CaptureNotFoundError` in `receipt_capture`). Import it from there; don't define a local copy.

## Conventions
- Tests that create, change or delete data use the `isolated_household` fixture (`tests/households.py`): a new household in a rolled-back transaction, with `act_as(role)` to switch the principal. Don't write another fixture like it.
- Transactions: one per request (`db/session.py`). Services `flush()`; they never `commit()`. The early commit in `services/maintenance.py` is deliberate: it makes the deletion durable before images are removed. No database work may follow it, and `test_reset_succeeds_through_the_real_request_session` guards that. Don't copy the pattern elsewhere.
- Routes are sync `def`. Do not add `async def` handlers that call the sync session.
- Errors: typed service exceptions (e.g. `RecurringExpenseNotFoundError`), never bare `LookupError`.
- `DELETE /recurring-expenses/{id}` returns 204 for an unknown id on purpose (idempotent; decision 2026-12-07).
- Money is `Decimal`, rounded to 0.01 with `round_money` (`app/services/money.py`; default ROUND_HALF_EVEN). Don't inline `quantize(Decimal("0.01"))`.

## Dependencies
- Prefer the stdlib or existing deps. A new dependency must be verified on PyPI, pinned to an exact version, and explained to the user.
- `httpx2` is intentional: the Starlette TestClient backend, verified.

## Gotchas
- **`Settings` reads `<repo>/.env`, but tests do not.** `tests/conftest.py` calls `tests/db_guard.py` before any app import. The guard turns off `.env` loading and refuses to run unless the exported `DATABASE_URL` names a database containing `test`. Keep the guard first in conftest. The app's CLI tools (`alembic`, `app.db.seed`) still read `.env`.
- `database/migrations/*.sql` is historical: Alembic 001 executes `001_initial_schema.sql`. Do not edit it.
- Files sync via Nextcloud and may get CRLF on disk. `.gitattributes` stores text with LF, so git ignores CRLF-only differences. Don't commit CRLF, and don't remove `.gitattributes`.
- Login lockout: the login route **returns** its 401/429 responses rather than raising them, because raising rolls back the request transaction and would discard the recorded failure. `tests/test_login_lockout.py::test_failures_are_committed_through_the_real_request_session` guards this. Adding a table means updating the expected lists in `tests/test_models.py`.
- OCR via Tesseract needs the system binary (`TESSERACT_COMMAND`). Azure OCR needs the endpoint and key in `.env`.
- Production is self-hosted on `server-nazareth` (Tailscale only; `docs/self-hosting.md`). CI deploys only when a commit lands on the protected `release` branch (a `main` → `release` PR; version from a `vX.Y.Z` in the PR title, else a patch bump) or on a manual "Run workflow" with an existing version (rollback). Merging to `main` runs the tests only. Merging into `release` is a production action. Receipt images and OCR still use Azure.

## Definition of done
- ruff check passes; pytest is green with Postgres; no new mypy errors in touched files versus `docs/baseline.md`.
- Acceptance criteria are ticked in the spec. No out-of-scope changes; follow-ups go to `docs/audit.md`.
