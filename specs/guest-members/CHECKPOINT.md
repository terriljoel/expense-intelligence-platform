# Checkpoint: guest members (updated 2026-12-07)

## Where we are
- **Branch:** `feat/guest-members`, stacked on `feat/bill-splitting` (pushed, PR not merged). Rebase onto `main` once bill splitting merges. Local only.
- **Spec:** `specs/guest-members/spec.md`, **Approved** 2026-12-07 (G1–G12).
- **Done:** step 1, migration `025_guest_members` (role `guest`; household-level guest audit events), `tests/test_guest_models.py`.

## Next steps (one commit each, test-first, `bash scripts/test-local.sh` before each commit)
1. ~~Schema~~ done.
2. ~~Guest service + routes~~ done (`app/services/guest.py`, `/household/guests` in `routes/invitations.py`, `tests/test_guests_api.py`): add / rename / remove (G1–G4, G10, G11); members list includes guests (G2); member endpoints reject guests for role change and password reset (G5).
3. ~~Guest payments~~ done (`paid_by_guest_id`; `tests/test_guest_payments_api.py`) (G7, G8) and checks that splits, balances and settle-ups work with guests (G6, G9).
4. ~~UI~~ done (awaiting the user's visual check) (G12): Guests card on Members, split editor, "Paid by" guest, Balances label.
5. Tick the spec, push, PR.

## How to resume
- Say "continue guest members from specs/guest-members/CHECKPOINT.md".
- Python: `export PATH="$HOME/miniconda3/envs/expense-intelligence/bin:$HOME/.docker/bin:$PATH"`. Run `git status` first (Nextcloud).
