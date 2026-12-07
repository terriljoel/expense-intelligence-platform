# Spec: Groups (trips, events, shared costs across households)

Status: Implemented; GR13 and GR16–GR19 awaiting manual check (2026-12-07)   ·   Owner: project owner   ·   Date: 2026-12-07
Source: user request 2026-12-07 ("group money should add individual expense right only the share"; "i also want option shared member to have choice choose which household the expense should go to"; "if i am planning to go for a trip with member of other household and create a trip and share expenses and see the expense share add bills and split how does that look like"; "like creating a group right"; "yes do it"). Builds on `specs/cross-household/spec.md`; mockup: https://claude.ai/artifact/V87Ufpf97YkcG7LDU4RCmr (screen "Proposed: a group across households").

## Problem & goal
Cross-household splits work receipt by receipt. Each household keeps its own ledger, so a trip with Jana and Max leaves balances spread over two ledgers: "Jana owes you €13" in one and "you owe Jana €8" in the other. Nothing gathers a trip's bills in one place. Goal: a **group** is a named set of people, possibly from different households, with:
- its own list of bills;
- one balance per person across all of the group's bills;
- the fewest payments that settle it.

A trip is one kind of group; an event or a shared flat are others.

## Design
- A group **belongs to the household that created it** (the "home household"). Its people are members and guests of the home household and people of linked households. Linked people already have a `linked` membership in the home household (cross-household X3). A group member is therefore a home-household membership, and the existing composite foreign keys keep working.
- A **group bill is a receipt** with a new nullable `group_id`. It is recorded in the household of the person who paid, as today (cross-household X8: payers stay local). So it shows in that household's receipts and, by each person's share, in each household's dashboard (X13, unchanged).
- **Group balance** = every approved receipt with this `group_id`, in whichever household, plus every settle-up with this `group_id`. Balances are keyed by person (user), not by household, so the trip nets out to one figure per person.
- **Group settle-ups** are settlements with `group_id`, stored in the home household's ledger. Both parties have a membership there, real or linked.
- Group money is settled in the group: receipts and settle-ups that carry a `group_id` are left out of the household balances (`/balances`, `/balances/linked`). See "Assumptions to confirm".

## Assumptions to confirm
1. **People from another household must be linked first** (the existing invite + owner/admin accept). This reuses the privacy rules already approved, and it means no stranger can be pulled into a group. Alternative: invite to a group by email directly, which needs its own accept flow.
2. **Group money stays out of household balances** (GR9). Confirmed by the user: in dashboards a group bill counts only as each person's share. Otherwise the same €40 would show in the group and again in a household balance, and could be settled twice.
3. **The quick "Add bill" form creates an approved receipt** with one line (description, amount), so it counts at once. Scanned receipts still go through the normal review, and count once approved.

## Requirements & acceptance criteria
| ID | Requirement | Acceptance criteria (testable) | Test(s) |
|----|-------------|--------------------------------|---------|
| GR1 | Create a group | WHEN an active member (owner, admin or member; not a guest or linked person) posts a name, kind (`trip`, `event`, `flat`, `other`), currency and optional start/end dates to `POST /groups` THE SYSTEM SHALL create the group in their household with them as its first person and its manager. End before start → 422 | `tests/test_groups.py` |
| GR2 | Add and remove people | The group's manager, or an owner/admin of the home household, SHALL be able to add active members and guests of the home household, and active linked people (people of linked households). Anyone else → 422. Removing a person whose group net is not 0 → 409. Guests and linked people are never managers | `tests/test_groups.py` |
| GR3 | Who sees a group | `GET /groups` SHALL list the groups where the current user is a person (from any of their households), plus all groups of the current household for its owner/admin. `GET /groups/{id}` for anyone else → 404 | `tests/test_groups.py` |
| GR4 | Add a bill | WHEN a group person with a login adds a bill THE SYSTEM SHALL record it as a receipt in that person's current household with the group's `group_id`. This is either a quick bill (description, amount, date, payer, split) or an existing receipt assigned to the group. Payers must be people of the recording household (X8); everyone in the split must be a person of the group; the currency must be the group's. Otherwise → 422 | `tests/test_groups.py` |
| GR5 | Bills list | `GET /groups/{id}/bills` SHALL list the group's receipts across households: date, description (merchant name, or the line of a one-line bill such as a quick bill), payer, total, each person's share, and the recording household. Bills of another household are summaries only (no lines, images, payment methods or notes, as X12). Drafts are shown only to their own household, marked draft, and do not count | `tests/test_groups.py` |
| GR6 | Group balance | `GET /groups/{id}/balance` SHALL return per person: paid, share, settled, net, and the household they belong to. Shares come from `receipt_consumption`. Nets sum to 0. Someone who belongs to two of the households is one person with one net | `tests/test_group_balance.py` |
| GR7 | Settle-up suggestions | The balance SHALL include the fewest-payments plan: repeatedly the largest debtor pays the largest creditor. Ties break by name, then id, so the plan is stable. After the suggested payments every net is 0 | `tests/test_group_balance.py` |
| GR8 | Record a group settle-up | WHEN either party, the group's manager or an owner/admin of the home household records a payment between two group people THE SYSTEM SHALL store it with `group_id` in the home household's ledger, audit it there, and the group balance SHALL reflect it. Over-paying is allowed (it flips the sign) | `tests/test_group_balance.py` |
| GR9 | Only the share is an expense; separate from household balances | Receipts and settle-ups with a `group_id` SHALL NOT count in `GET /balances` or `GET /balances/linked`. In every dashboard a group bill counts **only as each person's share**, never as the amount paid: the person view counts that person's share, and the household view counts the sum of its own people's shares (X13, GR15). What someone paid for others, and settle-ups, are never expenses. Example: Terril pays the €640 apartment for 4 people → €160 in Terril's view, €320 (Terril + Alex) in Personal Household, €320 (Jana + Max) in Müller household | `tests/test_group_balance.py` |
| GR10 | Close and reopen | The manager or an owner/admin of the home household SHALL be able to close a group: no new bills or people (409), settle-ups still allowed. Reopen undoes it. A group with no bills can be deleted | `tests/test_groups.py` |
| GR11 | Links and groups | Unlinking two households SHALL be refused (409) while they share an open group; close it first. After unlinking, people keep read access to closed groups they are in and can still record settle-ups there | `tests/test_groups.py` |
| GR12 | Audit | Group created, person added/removed, closed, reopened and deleted SHALL be audited in the home household under the acting person | `tests/test_groups.py` |
| GR14 | Choose where to record | WHEN a person who is a real member of more than one household adds a bill THE SYSTEM SHALL let them choose which of their households records it ("Record in"), defaulting to the household they are using. Payer and payment method then come from that household (X8). Others see no choice | `tests/test_shared_member_choice.py` |
| GR15 | Choose where my share counts | A person who is a real member of more than one household SHALL be able to choose, for their own share of a receipt, which of those households' dashboards counts it. This applies to group bills and ordinary receipts. The default is the receipt's household (today's behaviour). Only that person can set it (others → 403). In a group they can set a default for the group, and change it per bill. The share counts in exactly one dashboard. The other household sees only that person's share and the receipt summary (merchant, date, category, total), never other people's shares, lines or images. Balances are unaffected (a choice of dashboard, not of ledger) | `tests/test_shared_member_choice.py` |
| GR13 | UI | A "Groups" page: list with total and your net per group, and a create form. The group view as in the mockup: people by household, totals, bills, an add-bill form with equal / amounts / items split, a who-is-up-or-down chart, settle-up suggestions. The receipt editor gets a "Group" picker. For people in several households: a "Record in" choice when adding a bill, and a "My share counts in" choice on the receipt and the group (GR14, GR15) | manual |
| GR16 | Groups page adds bills through Receipts | The Groups page SHALL NOT have its own add-bill form. A group's page SHALL offer **Scan receipt** and **Enter manually** (open group only); each switches to the Receipts tab, opens that form with the Group field set to this group, and notes the household that will record it (the current one). Group bills are ordinary receipts: draft, review, splits, payments and approve, as for any receipt (user 2026-12-07: "same receipt feature as OG") | manual |
| GR17 | Group on create | The manual-entry form and the scan "create draft" form SHALL have a **Group** field listing open groups the user can see, in the receipt's currency. `POST /receipts` SHALL accept an optional `group_id`, checked as `PUT /receipts/{id}/group` (group visible, open, home household is the receipt's or linked to it; else 404/409/422) and set in the same transaction as the receipt | `tests/test_group_receipts.py` |
| GR18 | Splitting a group receipt | WHEN a draft receipt has a group THE SYSTEM SHALL offer as split people the group's people who can be split in the receipt's household, all ticked by default for a new split; GR4 checks still apply on approve | manual |
| GR19 | Back to the group | A receipt with a group SHALL show a link back to that group's page; bills on the group page still open their receipt | manual |

## Non-goals
- Converting currencies; a group has one currency (other currencies → 422).
- Groups whose people come from households that are not linked to the home household.
- Guests of a linked household (guests are never linked).
- Receipt line items or images of another household inside the group.
- Reminders, notifications or payment links.

## Constraints
- Stack as pinned in AGENTS.md. One Alembic revision, `027_groups`:
  - `groups` (home household, name, kind, currency, start/end, status, manager, created at/by);
  - `group_people` (group, user) with a composite FK to `household_members` of the home household;
  - nullable `group_id` on `receipts` and `settlements`;
  - `share_households` (receipt, user, household) for GR15, and `group_people.share_household_id` for the group default;
  - new audit event types.
  - Update `tests/test_models.py`.
- Logic in `app/services/group.py`, with routes thin and sync. Shares come from `settlement.receipt_consumption`, with no second copy of the share rules. Access reuses `get_current_principal` and `is_household_admin`.
- A receipt's `group_id` may only point to a group whose home household is the receipt's household or linked to it. This is checked in the service, and tested.

## Edge cases & errors
- **Someone who is a member of both households** (for example Jana is also a member of your household). They are one person in the group with one net (GR6). They choose which of their households records a bill they pay (GR14), and which household's dashboard counts their share (GR15, default: the receipt's household). Their share counts exactly once.
- A share counted in another household whose person later leaves it: the share returns to the receipt's household.
- Where a share counts, in order (`app/services/share_household.py`): the person's choice for the receipt; their default for the receipt's group; the receipt's household if they belong to it in their own right; else their own household linked to the receipt's household (active first, then the one joined first). A choice only holds while they still belong to the chosen household. This also fixes a double count found while building GR15: a receipt of a third household, linked to both households of someone who belongs to two, counted their share in both.
- A receipt moved out of a group (group cleared) returns to the household balances.
- Voiding a group bill removes it from the group balance; reopening a receipt makes it a draft again (no longer counted).
- Household reset deletes that household's group bills and its groups; other households' bills in those groups lose their `group_id` (`ON DELETE SET NULL`) and return to their household balances.

## Steps (one commit each)
1. Migration `027`, models, create/list/view/people/close (GR1–GR3, GR10–GR12).
2. Bills in groups, group balance, suggestions, group settle-ups, household-balance exclusion (GR4–GR9).
3. Shared member choices: record in, share counts in; dashboard counting follows the choice (GR14, GR15).
4. UI (GR13), manual check. Adds `GET /groups/{id}/my-payment-methods?household_id=` so the bill form can offer your own payment methods in the household that records the bill.
5. Group bills through Receipts (GR16–GR19): `group_id` on receipt create, the Group field, the group buttons; the old bill form removed.

## Open questions
- [x] GR1–GR15 and assumptions 1–3 approved by the user 2026-12-07 ("kool").
- [x] GR16–GR19 approved 2026-12-07. Decisions: (1) the "Record in" choice of the old bill form goes; someone in several households switches household first, "My share counts in" (GR15) stays; (2) group bills are ordinary receipts that count once approved, which replaces assumption 3 for the UI; (3) `POST /groups/{id}/bills` and `/my-payment-methods` stay in the API, unused by the UI; their removal is a follow-up in `docs/audit.md`.
- [ ] Merge order: this branch starts from `feat/cross-household-splits` and merges after it.
