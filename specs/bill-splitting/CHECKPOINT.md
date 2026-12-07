# Checkpoint: bill splitting (paused 2026-12-07)

## Where we are
- **Branch:** `feat/bill-splitting`, stacked on `refactor/owner-scope-predicate` (Tier 3, tasks 12–17). Local only, not pushed.
- **Refactor branch:** pushed to origin, **PR not opened yet** (`gh` isn't installed). Open it here:
  https://github.com/terriljoel/expense-intelligence-platform/compare/main...refactor/owner-scope-predicate?expand=1
  The PR description was drafted in the session scratchpad, which may be gone; ask Claude to regenerate it. Merging to `main` deploys to production.
- **Phase:** A (kickoff). The interview is done and the spec is written (`specs/bill-splitting/spec.md`, **Status: Draft**). **No feature code yet.**

## Waiting on you (before any code)
1. Answer the spec's open questions:
   - **Q1:** who may record a settle-up?
   - **Q2:** can "apply to all" use fixed amounts?
   - **Q3:** UI in the same branch?
2. Review R1–R17, then set the spec to **Approved**.

## Next steps (after approval), one Phase B loop each, test-first, `bash scripts/test-local.sh` before each commit
1. **Model + migration:** Alembic `024_bill_splitting`, with:
   - a split type on the line;
   - a shares table (item, household, user, input value, amount);
   - a `settlements` table.
   
   Add the new tables to `tests/test_models.py`.
2. **Split maths (pure functions, unit tests):**
   - equal and percentage splits with largest remainder (ties: ascending `user_id`);
   - fixed-amount validation and negative lines;
   - payers pro rata (R1–R5).
3. **Service `app/services/split.py` + routes:**
   - set, clear and apply-to-all (R6–R11);
   - draft-only, active members, audit events.
4. **Balances + settle-ups:** service + routes (R12–R16). Invariant: the nets in each currency sum to 0.00.
5. **UI:** split editor + Balances view in `app/static` (R17, if Q3 = same branch).
6. Tick the spec criteria, open a PR (rebase onto `main` once the refactor PR has merged).

## How to resume tomorrow
- Say: "continue bill splitting from specs/bill-splitting/CHECKPOINT.md".
- Python: always the conda env, `export PATH="$HOME/miniconda3/envs/expense-intelligence/bin:$HOME/.docker/bin:$PATH"` (`conda activate` doesn't work in Claude's shell). Never the system Python.
- Watch out: Nextcloud deleted `apps/api/app/schemas/household.py` from disk once (restored from git). Run `git status` first and restore any unexpected `D` files with `git restore <path>`.

## Follow-ups waiting elsewhere (`docs/audit.md`)
- **X9:** currency fields that reject lowercase vs fields that uppercase it (needs a decision).
- **X10:** duplicated household-name validator.
- **P1:** the receipts route still reads the DB directly.
- Tier 4, tasks 18–21: mypy to zero, ruff format, tidying, migration trees.
