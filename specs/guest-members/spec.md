# Spec: Guest members (people without a login)

Status: Implemented, awaiting manual check of G12 (2026-12-07)   ·   Owner: project owner   ·   Date: 2026-12-07
Source: bill-splitting follow-up (`specs/bill-splitting/spec.md`, "Proposed follow-ups"); user request 2026-12-07: "add expense to a third person who is not using the app, for my reference".

## Problem & goal
Splits, balances and settle-ups only work between household members, and members need an account. People you shop or eat with who don't use the app (a friend, a member of another household) can't be included. Goal: name such a person once, then split with them, record that they paid, and track who owes whom, exactly like a member.

## Decisions (interview, 2026-12-07)
- A guest can be a **beneficiary** and can also be the **payer** of a receipt ("Sam paid, I owe Sam").
- **Any member** may add, rename and remove guests; these changes are audited.
- Turning a guest into a real account (claiming their history) is a **follow-up**, not in this feature.
- Branch: `feat/guest-members`, stacked on `feat/bill-splitting` (rebase onto `main` after that PR merges).

## Design
A guest is a `User` with no email and no credential (so login is impossible) and a `household_members` row with the new role **`guest`**. Splits, balances and settle-ups already key on household membership, so they work for guests without changes. People in another household are added as guests of this household; nothing is shared between households.

## Requirements & acceptance criteria
| ID | Requirement | Acceptance criteria (testable) | Test(s) |
|----|-------------|--------------------------------|---------|
| G1 | Add a guest | WHEN an active member posts a display name to `POST /household/guests` THE SYSTEM SHALL create a guest (no email, no credential, role `guest`) in the current household and return it; a blank name or one used by another active person in the household (case-insensitive) is rejected (422 / 409) | `tests/test_guests_api.py` (adds_a_guest, names_must_be_present_and_unique) |
| G2 | List guests | WHEN members are listed (`GET /household/members`) THE SYSTEM SHALL include active guests with `role = "guest"` and `email = null` | `tests/test_guests_api.py` (adds_a_guest) |
| G3 | Rename a guest | WHEN a member renames a guest (`PATCH /household/guests/{id}`) THE SYSTEM SHALL update the name (same rules as G1); an id that is not an active guest of this household gives 404 | `tests/test_guests_api.py` (rename_a_guest) |
| G4 | Remove a guest | WHEN a member removes a guest (`DELETE /household/guests/{id}`) THE SYSTEM SHALL deactivate the membership: past splits, payments and balances are kept, settle-ups with them stay possible, and they can no longer be chosen as a beneficiary or payer | `tests/test_guests_api.py` (remove_a_guest, removed_guest_cannot_join_new_splits) |
| G5 | Guests cannot sign in or gain rights | THE SYSTEM SHALL never authenticate a guest; the member endpoints SHALL reject changing a guest's role or a member's role to `guest`, and invitations never create guests | `tests/test_guests_api.py` (guests_get_no_role_or_password, only_guests) |
| G6 | Split with guests | WHEN a split names an active guest THE SYSTEM SHALL accept it like a member (bill-splitting R1–R11 unchanged) | `tests/test_guest_payments_api.py` (guest_paid_dinner_split_balance_and_settle) |
| G7 | Guest pays | WHEN a member adds a payment with `paid_by_guest_id` (and no payment method) to a draft receipt THE SYSTEM SHALL record it as paid by that guest; the guest must be active in this household (else 422). Editing and deleting work as for other payments | `tests/test_guest_payments_api.py` (records_that_a_guest_paid, invalid_guest_payments, any_member_can_edit_and_delete) |
| G8 | Guest payments are visible | WHEN payments are listed THE SYSTEM SHALL show guest payments to every member (not only owners), with the guest's name and no payment method | `tests/test_guest_payments_api.py` (records_that_a_guest_paid) |
| G9 | Balances and settle-ups | WHEN balances are read THE SYSTEM SHALL include guests like members (paid, share, net); settle-ups with a guest follow bill-splitting R13 (recorded by the other party or an owner) | `tests/test_guest_payments_api.py` (guest_paid_dinner_split_balance_and_settle) |
| G10 | Audit | WHEN a guest is added, renamed or removed THE SYSTEM SHALL record an audit event (`guest_added`, `guest_renamed`, `guest_removed`) with the guest's id and name | `tests/test_guests_api.py` (event assertions); `tests/test_guest_models.py` |
| G11 | Household isolation | THE SYSTEM SHALL never accept or show a guest of another household (404 / 422) | `tests/test_guests_api.py` (other_households_guests) |
| G12 | UI | Members page: a Guests card to add, rename and remove guests. Split editor: guests listed and marked "guest", unticked by default. Payment form: "Paid by" can be a guest (no method). Balances: guests shown with a "guest" label | manual: see "G12 manual check" below |

## G12 manual check
1. Members: the Guests card lists guests separately from People. Add "Sam"; adding "sam" again shows "Someone in this household already has that name". Rename and remove work.
2. Receipt (draft): in Payments, choose "Sam (guest)" under "Paid by a guest", amount = total. The payment reads "Paid by a guest · paid by Sam".
3. Split card: Sam is listed as "Sam (guest)" and unticked by default; tick Sam, split equally, save.
4. Approve. Balances: Sam shows "· guest" and "Is owed"; record a settle-up to Sam from the settle-up form.

## Non-goals (explicitly out of scope)
- Claiming a guest's history when they later get an account (follow-up).
- Guests logging in, receiving email, or seeing anything.
- Sharing splits or balances with another household.
- Payment methods for guests.

## Constraints
- Stack as pinned in AGENTS.md; one new Alembic revision (`025_guest_members`): role `guest` allowed; audit events may be household-level for guest events. New tables (if any) go into `tests/test_models.py`.
- Reuse: `get_current_principal`, `record_audit_event`, `list_members`, the household member services, typed exceptions, `isolated_household` + `add_member()`.
- Guest logic lives in a service (e.g. `app/services/guest.py`); routes stay thin and sync.

## Edge cases & errors
- A guest's name may match a former (inactive) person's name; only active names must be unique.
- Removing a guest who still has a non-zero balance is allowed; the balance stays visible (bill-splitting edge case for former members).
- Household reset keeps guests (they are people, like members), but deletes their receipts, payments and settle-ups with everything else.
- The owner count and "last owner" rules ignore guests.
- Changing who paid: a guest payment can be switched to a member's method by editing it; to switch to a guest, delete and re-add.
- The audit actor of `payment_added` is now the person who entered it (it used to be the payer).

## Open questions
- [x] none; G1–G12 approved by the user 2026-12-07.

## Proposed follow-ups (not in this feature)
- Claim a guest: an invitation can name a guest, and accepting it turns the guest into the new account with all history.
