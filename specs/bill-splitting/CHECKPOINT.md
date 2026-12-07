# Checkpoint: bill splitting (updated 2026-12-07)

## Where we are
- **Branch:** `feat/bill-splitting`, based on `main` (via the merged Tier 3 branch). Pushed to origin; PR not opened yet.
- **Refactor branch:** merged into `main` as PR #3 (merge `33338de`, checked 2026-12-07). The merge adds nothing beyond `450b93d`, so this branch needs no rebase; a PR to `main` shows only the bill-splitting commits.
- **Phase:** B (build). Spec **Approved** 2026-12-07 (Q1: settle-ups by a party or an admin; Q2: apply-to-all accepts fixed, 422 unless it fits every line; Q3: UI in this branch).
- **Done:** step 1 (model + migration `024_bill_splitting`, `tests/test_split_models.py`); step 2 (pure maths `compute_shares`/`payer_shares`/`compute_bill_shares` in `app/services/split.py`, `tests/test_split_math.py`).
- Step 3 done: split service (`app/services/split.py`), routes `app/api/routes/splits.py` (`PUT/DELETE /receipts/{id}/items/{item_id}/split`, `PUT/DELETE /receipts/{id}/split`), item/receipt responses show splits, line changes re-sync via `receipt._resync_splits`, audit types `item_split_*`/`bill_split_*` added in 024. Tests: `tests/test_splits_api.py`.
- Step 4 done: `app/services/settlement.py` (settle-ups + `household_balances`), routes `app/api/routes/settlements.py` (`GET /balances`, `GET/POST /settlements`, `DELETE /settlements/{id}`); audit_events gets nullable `receipt_id` + `settlement_id` (024); reset deletes settle-ups. Tests: `tests/test_settlements_api.py`.
- **Revised 2026-12-07:** whole-bill split = equal/percentage/fixed against the bill total (spec R7, R7a, R10, R11). Schema: `receipts.split_type`, `receipt_bill_splits`, line split type `bill` (migration 024 amended; it was never pushed).

## Next steps (after approval), one Phase B loop each, test-first, `bash scripts/test-local.sh` before each commit
1. ~~**Model + migration:**~~ done. Alembic `024_bill_splitting`, with:
   - a split type on the line;
   - a shares table (item, household, user, input value, amount);
   - a `settlements` table.
   
   Add the new tables to `tests/test_models.py`.
2. ~~**Split maths (pure functions, unit tests):**~~ done.
   - equal and percentage splits with largest remainder (ties: ascending `user_id`);
   - fixed-amount validation and negative lines;
   - payers pro rata (R1–R5).
3. ~~**Service `app/services/split.py` + routes:**~~ done.
   - line split set/clear; whole-bill split set/clear with derived line shares; one scope at a time (409); re-derive on line add/change/delete (R6–R11);
   - draft-only, active members, audit events.
4. ~~**Balances + settle-ups:**~~ done. service + routes (R12–R16). Invariant: the nets in each currency sum to 0.00.
   Also add `settlements` to the household data reset (`services/maintenance.py` delete + counts) with a test; shares already go with receipts via the FK cascade.
5. ~~**UI:**~~ done (awaiting the user's visual check). split editor + Balances view in `app/static` (R17, if Q3 = same branch).
6. ~~Tick the spec criteria, push~~ done (user checked the UI 2026-12-07; branch pushed). **Remaining:** the user opens the PR (https://github.com/terriljoel/expense-intelligence-platform/pull/new/feat/bill-splitting); merging deploys to production and runs migration 024 on Neon.
7. Next feature candidate: guest members (see spec follow-ups); user to confirm.

## How to resume tomorrow
- Say: "continue bill splitting from specs/bill-splitting/CHECKPOINT.md".
- Python: always the conda env, `export PATH="$HOME/miniconda3/envs/expense-intelligence/bin:$HOME/.docker/bin:$PATH"` (`conda activate` doesn't work in Claude's shell). Never the system Python.
- Watch out: Nextcloud deleted `apps/api/app/schemas/household.py` from disk once (restored from git). Run `git status` first and restore any unexpected `D` files with `git restore <path>`.

## Follow-ups waiting elsewhere (`docs/audit.md`)
- **X9:** currency fields that reject lowercase vs fields that uppercase it (needs a decision).
- **X10:** duplicated household-name validator.
- **P1:** the receipts route still reads the DB directly.
- Tier 4, tasks 18–21: mypy to zero, ruff format, tidying, migration trees.
