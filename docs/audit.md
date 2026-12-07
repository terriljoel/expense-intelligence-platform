# Phase 0 audit

Recorded: 2026-12-06 · Commit `81f7701` · Read-only: no code was changed.
Paths are relative to `apps/api/` unless they start with the repo root.
Checks and results are in `docs/baseline.md`.

## Map

- **Stack:**
  - Python 3.11 (Dockerfile, CI)
  - FastAPI 0.139.2, SQLAlchemy 2.0.51, Alembic 1.18.5, psycopg 3.3.4, pydantic-settings 2.14.2
  - PostgreSQL 16
  - A vanilla-JS frontend served by FastAPI: `app/static/app.js` (1,123 lines) and `app/static/js/product-intelligence.js`
- **Layout:**
  - `app/api/routes` holds 13 routers with about 70 endpoints.
  - Business logic is in `app/services`.
  - ORM models are in `app/models`.
  - Pydantic schemas are in `app/schemas`.
  - `app/product_intelligence` holds the providers (Open Food Facts, Search-a-licious, Tavily), rankers and a LangGraph orchestration.
  - `app/integrations/azure` holds Blob storage and Document Intelligence.
- **Entry point:** `app.main:app`. Each request gets one transaction via `SessionLocal.begin()` (`app/db/session.py:27`).
- **CI** (`.github/workflows/pipeline.yml`) runs, in order:
  1. `ruff check`
  2. `alembic upgrade head` against Postgres 16
  3. the seed
  4. `pytest`
  5. a migration head check
  6. `docker build`
  7. on `main` and on tags: push to ACR, run Neon migrations, deploy to an Azure Web App
- **No** AGENTS.md, CLAUDE.md, spec, lockfile, or `.gitattributes`.

## 1. Dependencies

| # | Finding | Evidence |
|---|---|---|
| D1 | No lockfile. Only direct dependencies are pinned, so transitive versions drift between CI runs. | `requirements.txt` only (88 packages are installed from 18 lines) |
| D2 | `langgraph>=1.0,<2.0` is the only unpinned dependency. It resolved to 1.2.25 today. | `requirements.txt` |
| D3 | `python-docx` is imported but not declared. It is only used by the root script `build_status_doc.py`. | `build_status_doc.py` |
| D4 | Runtime and dev/test deps are mixed in one file, so pytest, ruff and mypy ship in the production image. | `requirements.txt`, `Dockerfile` |
| D5 | `httpx2==2.7.0` was checked and is **legitimate**: `pydantic/httpx2` on PyPI, and Starlette's `full` extra lists `httpx2>=2.0.0`. Not a slopsquat. | PyPI JSON |
| D6 | Tesseract is a required system binary that is not in the Dockerfile. In the container, OCR depends on `OCR_PROVIDER=azure`. *(Unverified whether prod uses tesseract.)* | `services/receipt_capture.py:77`, `Dockerfile` |

## 2. Duplication

The clone detector (pylint duplicate-code, 6+ lines) found 16 blocks. They are mainly
model column boilerplate (low value) plus the two Open Food Facts providers. The
concept-level duplicates below matter more:

| # | Concept | Implementations | Preferred |
|---|---|---|---|
| X1 | Owner-or-global-admin rule | `api/dependencies.py:87`, `routes/receipts.py:77`, `routes/payment_methods.py:27` | `dependencies.py` |
| X2 | Not-found exceptions defined twice | `MerchantNotFoundError`: `services/merchant.py:15` and `services/receipt.py:33`. `ReceiptItemNotFoundError`: `services/product.py:19` and `services/receipt.py:49`. `CaptureNotFoundError` (`receipt_capture.py:47`) vs `ReceiptCaptureNotFoundError` (`receipt.py:73`) | the owning module (merchant / receipt / receipt_capture) |
| X3 | SHA-256 token hashing | `services/auth.py:47`, `services/invitation.py:31` | `services/auth.py` |
| X4 | Text normalization | `services/text_normalization.normalize_text`, `merchant.normalize_merchant_name` / `normalize_merchant_address` (identical bodies), `duplicate_receipt.normalize_receipt_number` | `text_normalization` |
| X5 | Validators | email validator: `schemas/auth.py:13` and `schemas/invitation.py:14`. Currency validator: `schemas/auth.py:44` and `schemas/household.py:37` | (none yet) |
| X6 | Money rounding | `dashboard._money` vs inline `quantize(Decimal("0.01"))` in `receipt.py:948`, `receipt_capture.py:161`, `azure/document_intelligence.py:134,200` | (none yet) |
| X7 | Password hasher instances | `services/auth.py:23`, `db/set_owner_password.py:14`, admin reset hashing inside `routes/invitations.py:203` | `services/auth.py` |
| X8 | Building `AuthenticatedUserResponse` | `routes/auth.py:114-122` and `:209-217` | — |
| X9 | Currency fields that **reject** lowercase (`pattern=r"^[A-Z]{3}$"`) vs household fields that **uppercase** it | `schemas/receipt.py`, `income.py`, `recurring.py` vs `schemas/validators.normalize_currency_code` | Needs a decision: unifying changes API behaviour (found in task 15) |
| X10 | Household-name `clean_name` validator | `schemas/auth.py` (`HouseholdCreateRequest`) and `schemas/household.py` (`HouseholdUpdate`) | `schemas/validators.py` (found in task 15) |

## 3. Inconsistent patterns

- **P1 Data access in routes.** These routes bypass the service layer:
  - `routes/recurring.py:59-64`: a delete that returns 204 even when nothing was found.
  - `routes/invitations.py:186-205`: password reset and session deletion.
  - `routes/invitations.py:372`.
  - `routes/receipts.py:130`. Still open after task 17: `routes/receipts.py` also reads `User` (`:93`, `:146`), `PaymentMethod` (`:148`) and the capture (`:127`) directly for response building. Follow-up, not in task 17's scope.

  **Preferred:** service functions, which most routes use.
- **P2 Error style.** Routes usually map typed service exceptions to `HTTPException`.
  `recurring` uses a bare `LookupError` instead (`services/recurring.py:36`).
  **Preferred:** typed exceptions.
- **P3 Explicit commit.** `services/maintenance.py:198` calls `session.commit()` inside
  the per-request `SessionLocal.begin()`. It is the only commit in `app/`. Everything
  else uses `flush()`.
- **P4 Async/sync mix.**
  - Two `async def` routes run sync DB and CPU work on the event loop: `routes/receipt_captures.py:74`, `routes/products.py:314`.
  - All other routes are sync.
- **P5 Audit coverage.** Only receipts write audit events. Income, payment methods, household and maintenance changes are not audited. *(This may be intended. It is an open question.)*
- **P6 Formatting.** 51 of 143 files are not `ruff format` clean, and CI does not enforce it.
- **P7 Two migration trees.**
  - `database/migrations/*.sql` stops at 016.
  - Alembic `alembic/versions` goes up to 022.
  - Alembic 001 executes `001_initial_schema.sql`.
  - `database/README.md` and the docs still show applying the SQL by hand.

## 4. Dead, stale or stray artefacts

- `DashboardMetric` (`schemas/dashboard.py:6`) is never referenced.
- `_alias_similarity` (`services/product.py:190`) is used only by a test.
- No TODO/FIXME/NotImplemented markers. No mock data in production paths.
- Repo root:
  - `docker-compose-old.yml` and `.env copy` are gitignored leftovers.
  - `activate_venv.bat` is tracked **and** gitignored.
  - A draw.io temp file `diagrams/.$expense-intelligence-multi-user.drawio.dtmp` is tracked.
  - `rendered_status_doc/` and `build_status_doc.py` are tooling with an undeclared dependency.
- Docs: `CODE_SIMPLIFICATION_PLAN.md` repeats its own content twice and has a stale
  baseline. `VERTICAL_SLICE_API_GUIDE.previous.md` matches the ignore rule `docs/*.previous.md`.
- No `.gitattributes`: a Windows/Nextcloud sync shows 26 files as modified, with only CRLF changes.

## 5. Risk areas

| # | Area | Finding | Severity |
|---|---|---|---|
| S1 | Tests vs real data | `Settings` always loads `<repo>/.env` (`core/config.py:72`). Running `pytest` locally uses whatever `DATABASE_URL` is in `.env`, and the tests write and seed data. If `.env` ever points at Neon or production, the test run writes there. | **High** |
| S2 | CSRF origin check | It trusts the client-supplied `X-Forwarded-Host` and `X-Forwarded-Proto` headers (`api/dependencies.py:47-50`). **Re-assessed 2026-12-07: not exploitable.** Cookies are SameSite=strict, `Sec-Fetch-Site: cross-site` is rejected first, and a cross-origin page cannot make a victim's browser send custom headers without a CORS preflight, which this app does not allow. | Low (hardening) |
| S3 | Cookie security | `session_cookie_secure` defaults to `False` (`core/config.py:21`). The prod value is unverified. | Medium (config) |
| S4 | Login | There is no rate limiting or lockout. Existing sessions are not rotated on login (`routes/auth.py:36-78`). | Medium |
| S5 | Data reset | `POST /maintenance/reset` deletes household receipts, captures, income and audit events. It is admin-gated and needs a confirmation phrase. A global admin can run it on any household they are in, whatever their role. It has **no HTTP-level test**. | Medium |
| S6 | Diagnostics | Full tracebacks (up to 16 KB) are kept in memory and returned to owners. Global admins see every household's errors (`services/diagnostics.py`). | Low–Medium |
| S7 | Scoping | Product and alias `session.get` calls (`services/product.py:94,113`, `product_intelligence/orchestration.py:298`). **Verified 2026-12-07: safe.** Non-deferrable composite FKs `(product_id, household_id) → products(id, household_id)` on receipt_items, product_aliases, product_evidence, knowledge_documents and knowledge_facts make cross-household links impossible, and orchestration also checks explicitly. Pinned by `tests/test_product_scoping.py`. | None |
| S8 | Unauthenticated endpoint | `GET /receipt-captures/upload-policy` exposes only size limits. | Low |

Positives (verified):
- Session tokens are hashed, and login uses a dummy hash so unknown users take the same time.
- Cookies are HttpOnly with SameSite=strict.
- Uploads are checked for size and magic bytes.
- There is no dev-auth bypass in request paths.
- No hard-coded secrets were found.

## 5b. Bugs found during task 3

| # | Finding | Evidence | Severity |
|---|---|---|---|
| F1 | The `/dashboard` and `/dashboard/export.csv` default `year`/`month` are computed **once, when the module is imported** (`Query(default=date.today().year)`). A server that runs into a new month keeps showing the previous month by default until it restarts. | `api/routes/dashboard.py:18-19,30-31` | Medium (wrong data shown) |

## 6. Test coverage gaps

No test calls these endpoint prefixes over HTTP. Some have service-level unit tests
only:
- `/dashboard`
- `/diagnostics`
- `/maintenance` (destructive reset)
- `/recurring-expenses`
- product-intelligence orchestration beyond 1 file

Also:
- The frontend JS has no tests.
- mypy is not in CI.
- The DB-backed half of the suite (61 tests) runs only in CI.

---

# Cleanup plan (proposed — awaiting approval and ordering)

Each task is one Phase B loop: small, independent, and followed by the full checks.
`[risk]` marks behaviour or security changes, which need explicit approval.

### Tier 0: safety nets first
1. ✅ *Done 2026-12-06 (`tests/db_guard.py`, `tests/test_db_guard.py`, `tests/conftest.py`).* **Isolate tests from `.env` (S1).** `tests/conftest.py` should refuse to run unless
   `DATABASE_URL` looks like a test DB, or an `env_file` override is used for tests. ~1 file.
2. ✅ *Done 2026-12-06 (`scripts/test-local.sh`).* **Local DB-backed test run.** Document one command for macOS/conda, using conda-forge
   `postgresql` or Docker. Record the full baseline and compare it with CI. Docs and
   script only.
3. ✅ *3a done 2026-12-06: `/maintenance/reset` + preview (`tests/test_maintenance_reset.py`, mutation-checked). 3b done: `/recurring-expenses` (`tests/test_recurring_api.py`, mutation-checked). Shared fixture `isolated_household` lives in `tests/households.py`. 3c done: `/dashboard` and CSV (`tests/test_dashboard_api.py`, mutation-checked). 3d done: `/diagnostics/errors` and the unhandled-error handler (`tests/test_diagnostics_api.py`, mutation-checked).* **Characterization tests** over HTTP for `/maintenance/reset`, `/recurring-expenses`,
   `/dashboard` and `/diagnostics` (section 6). Do this before any refactor of those areas.
4. ✅ *Done 2026-12-07. The repo was already LF, so renormalizing changed no content. The 27 CRLF/mixed working-tree files now show as clean.* **Add `.gitattributes`** (`* text=auto eol=lf`, keep `*.bat`/`*.cmd` as CRLF) to stop
   the CRLF churn. Agree on a normalization commit first.

### Tier 1: dependency hygiene
5. ✅ *Done 2026-12-07. Option A: pip lock for the image and CI, conda for the local env. `httpx2` turned out to be a runtime dep via langsmith, so it stays pinned in `requirements.txt`. The image went from 1.16 GB to 934 MB with the same 82 API operations.* Pin `langgraph` exactly (D2). Split `requirements.txt` into runtime and dev files so test
   tools stay out of the image (D4). Add a lockfile, e.g. `pip-compile` or `uv pip compile`
   (D1). Lockfile tooling needs your choice.
6. ✅ *Done 2026-12-07: `python-docx==1.2.0` is in `requirements-dev.txt`.* Declare `python-docx` for `build_status_doc.py`, or move that script out of the repo (D3).

### Tier 2: risk fixes `[risk]`
7. ⏸ *Deferred 2026-12-07: S2 re-assessed as Low. Production runs on the default `*.azurewebsites.net` domain behind App Service's TLS front end, and the app relies on `X-Forwarded-Proto` there. A change risks breaking production logins for little gain. Revisit only with captured production request headers.* CSRF: only honour `X-Forwarded-*` when a trusted-proxy setting is enabled (S2).
8. ✅ *Done 2026-12-07: the cookie is `Secure` when configured **or** when the request arrived over https (X-Forwarded-Proto from Azure). Production is secure whatever its setting, and local/LAN http keeps working. Test first.* Confirm the production `SESSION_COOKIE_SECURE=true`. Consider making `true` the default with a dev override (S3).
9. ✅ *Lockout done 2026-12-07: 10 failures for an email within 15 min lock it, counted in the DB (`login_failures`, migration 023). It returns 429 + Retry-After, unknown emails are treated the same, and a success clears the count. Settings: `LOGIN_MAX_FAILURES`, `LOGIN_LOCKOUT_MINUTES`. Still open: rotate existing sessions on login.* Add login rate limiting or lockout, and rotate the session on login (S4). Needs a spec.
10. ✅ *Done 2026-12-07: verified safe by DB constraints and pinned by tests; no code change needed.* Verify household scoping for the product and alias lookups (S7). Test first.
11. ✅ *Done 2026-12-07: keep the commit. It is deliberate: rows are committed before images are deleted. Verified against the real `SessionLocal.begin()` session: the reset works, but any DB work after the commit would raise. Added a code comment and a real-session test (mutation-checked). S5 (global-admin reset) is unchanged and still needs your decision.* maintenance reset: remove the explicit `commit()` (P3), or document why it is needed. Decide whether a global admin without owner role may reset (S5).

11b. ✅ *Done 2026-12-07 (test written first and seen failing).* Fix F1: compute the dashboard's default period per request, e.g. `year: int | None = None`, resolved inside the handler. Test it with a frozen or injected date.

### Tier 3: de-duplication (behaviour-neutral)
12. ✅ *Done 2026-12-07: `is_household_admin` and `payment_scope_user_id` in `dependencies.py` replace `_payment_scope` (receipts) and `_visible_user_id` (payment_methods); `require_household_admin` uses the same predicate. Characterization tests were added first: member/owner/global-admin visibility for payment methods and receipt payments (`tests/test_payment_methods.py`, mutation-checked). `isolated_household` gained `add_member()` and `act_as(..., user_id=)`.* Use `dependencies.py`'s owner/admin predicate in receipts and payment_methods (X1).
13. ✅ *Done 2026-12-07: one class per concept, in its owning module: `MerchantNotFoundError` (merchant), `ReceiptItemNotFoundError` (receipt), `CaptureNotFoundError` (receipt_capture; `ReceiptCaptureNotFoundError` removed). Callers and routes import from the owner. Behaviour-neutral: each copy was raised and caught only in its own call chain. HTTP 404 details pinned first by `tests/test_not_found_errors.py` (mutation-checked).* Remove the duplicate not-found exception classes (X2).
14. ✅ *Done 2026-12-07: `services/auth.hash_token` is the one token hasher (invitation's `_hash_token` removed); `set_owner_password` uses the shared `password_hash`; the admin reset is `household.reset_member_password` (new typed `PasswordLoginNotConfiguredError`; it now locks the membership row like the other member actions). Tests first, mutation-checked: reset 404s/403, only the target's sessions revoked, invitation tokens stored as `sha256(token)`. The other route-level DB access in invitations stays with task 17.* Share the token-hash helper (X3) and the password hasher (X7). Move the admin password reset into a service (P1).
15. ✅ *Done 2026-12-07: `schemas/validators.py` (`normalize_email`, `normalize_currency_code`) backs the four duplicated validators, with identical messages; `services/money.round_money` (ROUND_HALF_EVEN, as before) replaces every inline cent `quantize` and backs `dashboard._money`. Tests first: `tests/test_validators.py`, `tests/test_money.py` (mutation-checked, incl. a half-up rounding mutation). Follow-ups X9, X10 added to section 2.* Shared email/currency validators (X5). One money-rounding helper (X6).
16. ✅ *Done 2026-12-07 (your choice: shared label key). `text_normalization.normalize_label` (whitespace + NFKC + casefold) backs both merchant key functions, which had identical bodies. Keys are byte-for-byte unchanged, so no data migration. Switching merchants to `normalize_text` would strip punctuation and change stored, unique keys, so that was rejected. Tests first: `tests/test_merchant_normalization.py` (mutation-checked, incl. NFKC and "merchant key = normalize_text").* Merchant normalization reuses `text_normalization` (X4).
17. ✅ *Done 2026-12-07: `recurring.delete_template` and typed `RecurringExpenseNotFoundError` (no more `LookupError`); DELETE keeps 204 for unknown ids (your decision: idempotent). Invitations: `invitation.email_has_account` backs preview, and the one `_user_id_by_email` query replaces three copies; role change uses `membership.user` (the unreachable "User not found" branch is gone). Tests first, mutation-checked: preview `existing_account` (case-insensitive), role-change response body. Receipts route DB access remains a follow-up (see P1).* Move route-level DB access in recurring and invitations into services, and use typed exceptions (P1, P2).

### Tier 4: tooling and tidying
18. Bring mypy to zero, file by file, starting with `dashboard.py` (29 errors). Then add mypy to CI.
19. Run `ruff format` once in its own commit. Then add `ruff format --check` to CI.
20. Remove `DashboardMetric`. Untrack `activate_venv.bat` and the draw.io temp file. Delete the duplicated half of `CODE_SIMPLIFICATION_PLAN.md`.
21. Reconcile the two migration trees: make `database/migrations` read-only history, and update the docs to say "Alembic only" (P7).

### Decisions (user, 2026-12-06)
- The plan order is approved. Start with task 1.
- Local DB-backed tests (task 2) will use **Docker**. Docker Desktop is not installed on the dev Mac yet.
- P5: audit only receipts, as today. **Keep as is.** This is not a cleanup item.
- D6: production OCR is **Azure Document Intelligence**. Tesseract does not need to be in the image.
- Lockfile tool: **conda**. Still open for task 5: the Docker image installs with pip from
  `requirements.txt`, so we must agree how the conda lock relates to the image.

- S5: a global admin **may do anything**, including resetting any household they are in. This is intended and pinned by `test_global_admin_with_member_role_can_reset_current_household` (2026-12-07).
- Task 9: lock the **account** after **10** failures within **15 min** for **15 min**, counted in the **database**.
- P5 update (2026-12-07, bill splitting): the audit trail now also covers **settle-ups**. `audit_events.receipt_id` is nullable, with a `settlement_id`; one of the two is required (migration 024).

### Still open
- Bill-splitting follow-ups (see `specs/bill-splitting/spec.md`): guest members without a login; people in another household (invite, or guest); simplified debts for 3+ members.
- Should the async routes (P4) stay async?
- Groups GR16 (2026-12-07): the UI adds group bills as ordinary receipts. `POST /groups/{id}/bills` (quick bill) and `GET /groups/{id}/my-payment-methods` are no longer used by the UI. Remove them, their schemas and tests, or keep them as an API-only shortcut.
