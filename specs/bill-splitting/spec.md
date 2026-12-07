# Spec: Bill splitting (line-item splits, balances, settle-ups)

Status: Implemented (2026-12-07; approved the same day)   ·   Owner: project owner   ·   Date: 2026-12-07
Source: project proposal: "ExpenseAllocation: payer, beneficiary and split; allocations sum exactly to expense amount", "Fixed and percentage splits reconcile without rounding error", "settlement".

## Problem & goal
Household members buy things for each other. The app records **who paid** a receipt (`ReceiptPayment`) but not **who it was for**, so nobody can see who owes whom. Goal: split receipt lines between members, show exact balances, and record paybacks until everyone is even.

## Decisions (interview, 2026-12-07)
- Split level: **per line item**. Split types: **equal, percentage, fixed**.
- Unsplit line: **personal to the payer(s)**. Discounts and fees: **split like any line**.
- Two scopes, each with equal, percentage or fixed: **one line**, or the **whole bill** (amounts against the bill total; revised 2026-12-07, replaces the first Q2 answer).
- Balances count **approved receipts only**. Settlement: **balances + recorded settle-ups** (no debt simplification).
- Editing: **any member, while the receipt is a draft**; locked after approval.
- Branch: `feat/bill-splitting`, stacked on `refactor/owner-scope-predicate` (rebase onto main after that PR merges).

## Users / context
- Members of one household (typically two) who shop for each other and settle up from time to time.
- Splits are set while reviewing a draft receipt, the same step where items are corrected.

## Terms
- **Payer**: a member with a `ReceiptPayment` on the receipt. **Beneficiary**: a member a line was (partly) for.
- **Share**: the part of one line's `line_total` assigned to one beneficiary, a `Decimal` rounded to 0.01.
- **Net balance** of a member, per currency = paid − consumed + settle-ups sent − settle-ups received. Positive means the member is owed money.

## Requirements & acceptance criteria
| ID | Requirement | Acceptance criteria (testable) | Test(s) |
|----|-------------|--------------------------------|---------|
| R1 | Split a line equally | WHEN a member sets an *equal* split on a draft receipt's line for N active members THE SYSTEM SHALL store N shares that sum exactly to `line_total`; leftover cents go one each to beneficiaries in ascending `user_id` order | `tests/test_split_math.py` (equal_*, invariant) |
| R2 | Split a line by percentage | WHEN percentages are given THE SYSTEM SHALL require each > 0 and their sum = exactly 100 (up to 2 decimals), else 422; shares are rounded by largest remainder (ties: ascending `user_id`) and sum exactly to `line_total` | `tests/test_split_math.py` (percentage*, invalid_percentages) |
| R3 | Split a line by fixed amounts | WHEN fixed amounts are given THE SYSTEM SHALL require each to have the line's sign and their sum = exactly `line_total`, else 422 | `tests/test_split_math.py` (fixed*) |
| R4 | Negative and zero lines | WHEN the line is a discount (negative) THE SYSTEM SHALL apply R1–R3 with the sign kept (shares ≤ 0); WHEN `line_total` = 0 THE SYSTEM SHALL accept equal/percentage and store zero shares | `tests/test_split_math.py` (discount, zero_line, invalid_fixed) |
| R5 | Unsplit = personal to payer | WHEN a line has no split THE SYSTEM SHALL assign it to the receipt's payers in proportion to their payment amounts (largest remainder, ties ascending `user_id`); with one payer, all of it goes to that payer. Existing receipts therefore create no debts | `tests/test_split_math.py` (payer*); `tests/test_settlements_api.py` (unsplit_receipts, line_splits_discounts_and_two_payers) |
| R6 | Remove a split | WHEN a member clears a line's split on a draft THE SYSTEM SHALL delete its shares, and the line falls back to R5 | `tests/test_splits_api.py` (clearing_a_line_split) |
| R7 | Whole-bill split | WHEN a member sets an equal, percentage or fixed split on a whole draft receipt THE SYSTEM SHALL store it on the receipt and derive every line's shares (line split type `bill`), atomically, replacing any per-line splits. The bill total is the sum of the line totals; fixed amounts must each have its sign and sum to it exactly (else 422; a 0.00 bill or a receipt without lines cannot take fixed). Each member's shares across lines sum exactly to their whole-bill share (equal/percentage: largest remainder of the bill total, ties ascending `user_id`); each line's shares sum exactly to its `line_total`, and each share is within 0.01 of its exact proportion | `tests/test_split_math.py` (whole_bill*); `tests/test_splits_api.py` (whole_bill_*) |
| R7a | One scope at a time | WHEN a whole-bill split is set THE SYSTEM SHALL reject setting or clearing a single line's split with 409 "Clear the whole-bill split first"; WHEN the whole-bill split is cleared THE SYSTEM SHALL remove all derived shares (every line falls back to R5) | `tests/test_splits_api.py` (replaces_line_splits, clearing_the_whole_bill) |
| R8 | Draft-only editing | WHEN the receipt is not a draft THE SYSTEM SHALL reject split changes with 409 "Only draft receipts can be edited" (same as items) | `tests/test_splits_api.py` (locked_after_the_draft_stage) |
| R9 | Valid beneficiaries | WHEN a beneficiary is not an **active member** of the receipt's household, or appears twice THE SYSTEM SHALL reject with 422; no cross-household access (404 for another household's receipt or line) | `tests/test_split_math.py` (duplicates); `tests/test_splits_api.py` (invalid, inactive_and_foreign, another_households) |
| R10 | Line changes | WHEN a split line's `line_total` changes THE SYSTEM SHALL recompute equal/percentage shares, and **clear** a fixed line split (the line falls back to R5). WHEN a line of a receipt with a whole-bill split is added, changed or deleted THE SYSTEM SHALL re-derive all lines' shares; a fixed whole-bill split whose amounts no longer sum to the new bill total is **cleared** (audit event) | `tests/test_splits_api.py` (line_total_change, deleting_a_line, follows_line_changes, fixed_whole_bill_cleared) |
| R11 | Responses show the split | WHEN receipt items are read THE SYSTEM SHALL include each line's split type, inputs and computed shares (empty if unsplit); WHEN a receipt is read THE SYSTEM SHALL include its whole-bill split type and inputs (null if none) | `tests/test_splits_api.py` (items show it, whole_bill_fixed) |
| R12 | Balances | WHEN `GET /balances` is called THE SYSTEM SHALL return each member's net balance per currency, counting only **approved** receipts (not drafts, not voided) plus settle-ups; the nets in each currency sum to exactly 0.00 | `tests/test_settlements_api.py` (whole_bill_split_creates_a_debt, only_approved, per_currency; every test asserts nets sum to 0) |
| R13 | Record a settle-up | WHEN a member records "A paid B amount X in currency C" (A ≠ B, both household members, X > 0) THE SYSTEM SHALL store it and include it in R12; only A, B or a household admin may record it, others get 403 (Q1) | `tests/test_settlements_api.py` (settle_up_clears_the_debt, who_may_record, invalid_settle_ups, former_members) |
| R14 | List and delete settle-ups | WHEN listed THE SYSTEM SHALL return the household's settle-ups, newest first; WHEN deleted by its creator or a household admin THE SYSTEM SHALL remove it (others get 403) | `tests/test_settlements_api.py` (newest_first, deleting_settle_ups) |
| R15 | Audit trail | WHEN a line or whole-bill split is set or cleared, or a settle-up is created or deleted THE SYSTEM SHALL record an audit event (`record_audit_event`) | splits: `tests/test_splits_api.py` (audit_trail, *_cleared); settle-ups: `tests/test_settlements_api.py` (settle_ups_are_audited) |
| R16 | Household isolation | WHEN a member of household H reads balances or settle-ups THE SYSTEM SHALL never include data from another household | `tests/test_settlements_api.py` (other_households_settle_ups_are_invisible) |
| R17 | UI | WHEN reviewing a draft receipt THE SYSTEM SHALL offer a split editor per line and one for the whole bill (equal / percentage / fixed); a Balances view shows the nets and a settle-up form | manual: see "R17 manual check" below |

## Acceptance (2026-12-07)
- [x] R1–R16: automated tests listed in the table pass (`bash scripts/test-local.sh`, 280 tests).
- [x] R17: manual check done by the user on a demo database (2026-12-07); the API flow behind it was also run end to end with real login sessions.

## Non-goals (explicitly out of scope)
- Simplified-debt / minimum-transfer suggestions (you chose "balances + record settle-ups").
- Splitting income, recurring templates, or a default split per household or merchant.
- Currency conversion: balances are shown per currency, never converted.
- Budgets (also in the proposal; a separate feature).
- People outside the household; editing splits after approval.

## Constraints
- Stack as pinned in AGENTS.md; one new Alembic revision (`024_bill_splitting`); new tables added to `tests/test_models.py`.
- Money: `Decimal` and `services/money.round_money`; all rounding done in exactly one place in the new service.
- Must reuse: `get_current_principal`, `require_household_admin` / `is_household_admin`, `record_audit_event`, the receipt draft check (`ReceiptNotEditableError`), typed service exceptions, `isolated_household` + `add_member()` for tests.
- New logic lives in `app/services/split.py` (no DB access in routes). Sync `def` routes.

## Edge cases & errors
- A receipt with no payments can't be approved, so it never counts in balances. A total of 0.00 contributes nothing.
- A member who later leaves keeps their balance; they can't be added as a new beneficiary (R9), but settle-ups with them are allowed (R13).
- Voiding an approved receipt removes it from the balances.
- Deleting a line deletes its shares.
- Balances: if an approved receipt's payments ever differ from its line total, the gap goes to the payers pro rata (R5), so the nets still sum to 0.00.
- Audit (R15): settle-up events have no receipt; `audit_events.receipt_id` is nullable with a `settlement_id` (no FK, so the event outlives a deleted settle-up); one of the two is required. Decided 2026-12-07.
- The household reset also deletes settle-ups; the export includes shares, whole-bill splits and settle-ups.
- A 0.00 line can't take a fixed split (it has no sign to keep): 422. Equal or percentage gives zero shares (R4).

## R17 manual check (two members, A and B)
1. Receipts → open a draft with lines 10.00 / 15.00 / 5.00. The Split card shows "Not split".
2. Apply to "Whole bill", Split by "Fixed amounts", A 12.00, B 18.00. The hint reads "Total €30.00 of €30.00"; Save is disabled while the totals don't match.
3. Save. The badge shows "Whole bill · Fixed"; the totals read A €12.00, B €18.00; each line shows its shares; the per-line "Split" buttons are gone.
4. Choose "Percentage": values prefill to 50.00 / 50.00. Untick B: the hint turns red. Remove split: lines go back to "Not split".
5. Click "Split" on one line, split it equally, save; only that line shows shares.
6. Add a payment of 30.00 by A, approve. The Split card is read-only.
7. Balances: A "Is owed", B "Owes", with Paid and share figures. "Settle up" on B prefills the form (B → A, amount). Record it; both show "Settled" and the settle-up is listed; its creator or an owner can delete it.

## Open questions
- [x] Q1: Who may record a settle-up? **Answer (2026-12-07): only the payer, the receiver, or a household admin** (R13).
- [x] Q2: Should a whole-bill split accept fixed amounts? **Answer (2026-12-07, revised the same day): yes, as amounts against the bill total, spread over the lines exactly to the cent** (R7). The first answer (same amounts on every line) is withdrawn.
- [x] Q3: UI in the same branch? **Answer (2026-12-07): same branch, separate commits** (R17).

## Proposed follow-ups (not in this feature)
- Simplified debts for 3+ members; a default split per household or merchant; splits on recurring templates.
- A dashboard figure for "my consumption" (what was spent *for* me rather than *by* me).
- **Guest members** (asked 2026-12-07): a named person without a login, added by an owner, who can be a beneficiary and settle up. Stored as a member so splits, balances and settle-ups work unchanged; an invitation could later claim the guest record.
- People in **another household**: not via a split (that would break household isolation, R16). Today: invite them into this household (accounts can belong to several), or use a guest member. A ledger shared between two households would be a separate, larger feature.
