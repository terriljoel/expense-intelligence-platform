# Spec: Splitting expenses across households

Status: Implemented, awaiting manual check of X16 (2026-12-07)   ·   Owner: project owner   ·   Date: 2026-12-07
Source: user request 2026-12-07 ("now cross household splitting of expenses"). Follows `specs/bill-splitting/spec.md` (follow-up "a ledger shared between two households") and `specs/guest-members/spec.md` (non-goal "sharing splits or balances with another household").

## Problem & goal
Splits, balances and settle-ups only see the people of one household. When you share a pizza with a friend who runs their own household in the app, you can only add them as a guest. Their household then never learns that they owe you, and their spending doesn't show the pizza. Goal: link two households once, then split a receipt with people of the other household. Both sides see what is owed, either side can record the settle-up, and each person's share counts in their own household's dashboard.

## Decisions (user, 2026-12-07)
- **Split with individual people** of the linked household, shown with their household ("Jana · Müller household"). Balances stay person to person.
- **Invite + accept**: any member asks by email; an owner or admin of the other household accepts. Either side can unlink later; past splits and balances stay.
- The other household sees **a summary and the split** of a shared receipt (merchant, date, category, total, everyone's share, who paid), read-only. It never sees the line items, payment methods or image.
- A shared receipt **counts in the other household's dashboard** at their people's share.

## Design
An accepted link gives every member of each household a **`linked` membership** in the other one: a `household_members` row with the new role `linked`. Splits, shares, balances and settle-ups already key on household membership (composite foreign keys), so they work for linked people with few changes, as they did for guests. A `linked` membership **never grants access**: it can't be selected as the current household, can't open anything there, and can't become an admin.

Each receipt stays in the household that recorded it, and so does its ledger. The other side reads it through the link.

## Assumption to confirm
- **My household's dashboard excludes what linked people consumed.** If I pay €40 and Jana's share is €13.33, my household's spending is €26.67 and hers is €13.33. Without this, the €13.33 would count in both households.

## Requirements & acceptance criteria
| ID | Requirement | Acceptance criteria (testable) | Test(s) |
|----|-------------|--------------------------------|---------|
| X1 | Request a link | WHEN an active member (not a guest or linked person) posts an email to `POST /household-links` THE SYSTEM SHALL record a pending request from their household to that person, and answer the same way (202) whether or not the email exists, so an email cannot be probed. Requests to your own household, or to an already-linked or already-requested household, change nothing | `tests/test_household_links_api.py` |
| X2 | See requests | `GET /household-links` SHALL list this household's links and requests: outgoing ones (with the invited email), and incoming ones addressed to any active member of this household (with the requesting household's name and requester) | `tests/test_household_links_api.py` |
| X3 | Accept or decline | WHEN an owner or admin accepts an incoming request THE SYSTEM SHALL link the two households and give every active owner, admin and member of each household a `linked` membership in the other. Declining or cancelling ends the request. Other roles get 403 | `tests/test_household_links_api.py` |
| X4 | Keep links current | WHEN someone joins, leaves or is removed from a linked household THE SYSTEM SHALL add or deactivate their `linked` memberships in the linked households. Guests are never linked | `tests/test_household_links_api.py` |
| X5 | Unlink | WHEN an owner or admin of either household unlinks THE SYSTEM SHALL deactivate the `linked` memberships both ways. Past splits, balances and settle-ups stay, and settle-ups remain possible; new splits with those people are refused | `tests/test_household_links_api.py` |
| X6 | No access through a link | A `linked` membership SHALL never become the current household (login, household switcher, `X-Household` choice): such a request gets 403/404. It never appears in the switcher and cannot be invited, promoted or given a password reset | `tests/test_household_link_access.py` |
| X7 | Split with linked people | WHEN a split is set (line or whole bill) THE SYSTEM SHALL accept active linked people as beneficiaries, like members; `GET /household/members` lists them with `role = "linked"` and their household's name | `tests/test_cross_household_balances.py` |
| X8 | Payers stay local | Linked people SHALL NOT be recorded as payers (422). If they paid, they record the receipt in their own household | `tests/test_cross_household_balances.py` |
| X9 | Balances, my side | `GET /balances` SHALL include linked people like guests (paid, share, net, marked with their household); the nets per currency still sum to 0 | `tests/test_cross_household_balances.py` |
| X10 | Balances, their side | `GET /balances/linked` (a separate endpoint, so `/balances` keeps its shape) SHALL return, per linked household and currency, the net of each of this household's people in that household's ledger, and who they settle with there (the people with the opposite sign) | `tests/test_cross_household_balances.py` |
| X11 | Settle up across | WHEN one of the two parties, or an owner/admin of either household, records a settle-up between a person of this household and a person of a linked household THE SYSTEM SHALL store it in the ledger of the household where the debt arose and audit it there. Both sides see it | `tests/test_cross_household_balances.py` |
| X12 | Shared receipts | `GET /shared-receipts` SHALL list the approved receipts of linked households that have a share for one of this household's people: merchant name, date, category, total, currency, who paid, and every share with name and household. It SHALL NOT expose lines, payment methods, images or notes. Drafts of the other household are not shown | `tests/test_cross_household_dashboard.py` |
| X13 | Dashboard | THE dashboard (household and person views) SHALL count this household's people's shares of linked households' approved receipts, by that receipt's date, category and merchant name. The household view SHALL exclude linked people's shares of this household's receipts. With no links, the dashboard is unchanged. A linked person has no person view in a household that is not theirs (404); a linked household's merchants show their name only | `tests/test_cross_household_dashboard.py` |
| X14 | Isolation | Households that are not linked SHALL see nothing of each other (404/422). After unlinking, each side keeps seeing only the history the link already produced | `tests/test_cross_household_dashboard.py` |
| X15 | Audit | Link requested, accepted, declined, cancelled and unlinked SHALL be audited in each household concerned (a request and its cancellation only in the asking household, which is the only one that knows of it for sure). A decline is recorded in the asking household under the person who asked, with the declining household in the event data, because audit actors must be members of the household | `tests/test_household_links_api.py` |
| X16 | UI | Members: a "Linked households" card (request by email, incoming requests with accept/decline, unlink). Split editor: linked people in their own group, unticked by default. Balances: a "With other households" section with a settle-up button. Receipts: a "Shared with us" list (read-only summaries) | manual |

## Non-goals
- Linked people paying on the other household's receipt (X8), or editing it.
- Sharing guests, products, merchants, payment methods or receipts' line items between households.
- Converting between currencies; balances stay per currency.
- Links between more than two households at once (each pair is its own link; a household can have several).

## Constraints
- Stack as pinned in AGENTS.md. One Alembic revision, `026_household_links`:
  - a `household_links` table (requester household, invited email, target household once accepted, status, who and when);
  - role `linked` allowed;
  - new audit event types.
  - Update `tests/test_models.py`.
- Link logic lives in `app/services/household_link.py`; routes stay thin and sync. Shares and balances reuse `split.py` and `settlement.py` (`receipt_consumption`), with no second copy of the share rules.
- Every query that resolves the current household or lists switchable households must exclude `linked` (X6). This is the security-critical part; it gets its own tests.

## Edge cases & errors
- A person who is a real member of both households is not given a `linked` membership where they already belong. Their shares there are their own household's spending, and they are not counted twice.
- Unlinking with open balances is allowed; the balances stay and can be settled.
- Household reset deletes this household's receipts and settle-ups (including shares of linked people) and ends its links.
- If a linked household is deleted, its `linked` memberships are deactivated.

## Steps (one commit each)
1. Migration `026`, model and role (X6 guard included and tested first).
2. Link requests, accept/decline/cancel, unlink, membership sync, audit (X1–X5, X15).
3. Splits, payers and balances on both sides, cross settle-ups (X7–X11).
4. Shared receipts and dashboard (X12–X14).
5. UI (X16), manual check.

## Open questions
- [x] X1–X16 and the dashboard assumption approved by the user 2026-12-07.

## Proposed follow-ups (not in this feature)
- Netting across ledgers: if I owe Jana €8 in her ledger and she owes me €13 in mine, both show separately; one €5 settle-up cannot clear both today.
- Deleting a cross-household settle-up from the other household's side. Today it is deleted in the ledger's household (by its recorder there or an owner).
