# Spec: Spending per member, product scope, discounts

Status: Implemented, awaiting manual check of D2, D4, D11 and D12 (2026-12-07)   ·   Owner: project owner   ·   Date: 2026-12-07
Source: user request 2026-12-07.

## Problem & goal
1. The dashboard shows household totals only; the user wants each person's spending, highest first, with guests optional.
2. Rent, utilities and other bills count as "products" (recurring templates create product lines), so they appear in Product Insights and the dashboard's top items.
3. A discount line cannot be entered: the form sends the positive amount the user types, and discounts must be negative (422).
5. (D7-D12) The user wants to see **their own** spending on the dashboard first, switch to any other person's, and still see the household total.
4. OCR keeps discounts printed under an item ("Rabatt 0,50-") as a separate line, often read as a positive amount, so the receipt does not balance.

## Decisions (user, 2026-12-07)
- A member's spending = **their share** (bill-splitting shares; unsplit lines go to the payers pro rata, as in balances).
- Products = **product lines** (never discount, fee, tax, deposit, adjustment) on receipts **outside** the bill categories `rent, utilities, health_insurance, university_fees, subscriptions, transport, travel`. Groceries, shopping, dining and **other** count.
- OCR discounts under an item are **merged into that item** (its total is reduced).
- Dashboard views (second request, 2026-12-07): one **person picker** ("Me", "Household", then each member and guest), defaulting to **Me**. **Every member** may view any person (Balances already show everyone's share).
- Branch: `feat/member-spending-and-products`, stacked on `feat/guest-members`.

## Requirements & acceptance criteria
| ID | Requirement | Acceptance criteria (testable) | Test(s) |
|----|-------------|--------------------------------|---------|
| D1 | Spending per member | WHEN the dashboard is read for a month THE SYSTEM SHALL return each person's share of that month's approved receipts in the dashboard currency, highest first; the shares sum to the month's approved receipt total for that currency. Guests are included and marked, so the UI can hide them | `tests/test_member_spending.py` |
| D2 | Guests optional | WHEN the dashboard shows spending per member THE SYSTEM SHALL hide guests by default and offer a toggle to include them | manual |
| D3 | Product scope | Product Insights (counts and list) and the dashboard's top items SHALL include only product lines of receipts outside the bill categories | `tests/test_product_scope.py` |
| D4 | Enter a discount | WHEN a user adds or edits a line of type Discount with a positive amount THE UI SHALL store it as negative (2.00 → −2.00) | manual |
| D5 | OCR discount sign | WHEN OCR reads a line whose amount is printed with a trailing or leading minus, or whose text is a discount word (Rabatt, Preisvorteil, Nachlass, Ersparnis, Coupon, Gutschein, Discount), THE SYSTEM SHALL treat its amount as negative | `tests/test_ocr_discounts.py` |
| D6 | OCR discount merge | WHEN an OCR discount line follows a product line THE SYSTEM SHALL subtract it from that product's total (and unit price) instead of keeping a separate line; a discount with no product above stays a discount line; a discount larger than the item stays a separate line | `tests/test_ocr_discounts.py` |
| D7 | Person view | WHEN `/dashboard` (and its CSV export) is read with `person_id` THE SYSTEM SHALL compute month, previous month and year spending, receipt count, average and largest, categories, monthly trend, top merchants and the day/week pattern from that person's **share** of each approved receipt in the dashboard currency (only receipts where the share is not zero count), and income from entries that person received. Without `person_id` the response is the household view, unchanged | `tests/test_member_spending.py` |
| D8 | Household context | WHEN a person is selected THE SYSTEM SHALL also return the household's month total and each month's household expense, so the UI can show the person's share of the household | `tests/test_member_spending.py` |
| D9 | Balance with household | WHEN a person is selected THE SYSTEM SHALL return their all-time net balance in the dashboard currency, the same figure as `/balances` | `tests/test_member_spending.py` |
| D10 | Who can be viewed | Any member may select any person of their household, current or former, member or guest; a `person_id` that is not in the household SHALL be refused with 404 | `tests/test_member_spending.py` |
| D11 | Picker | THE UI SHALL show a "View" picker on the dashboard: Me (default), Household, then the other members and the guests. Products and product families stay household-wide and say so | manual |
| D12 | Person visuals | IN a person view THE UI SHALL show: KPIs (their spending with change vs last month, share of the household's month, balance with the household, spent this year); their income vs their spending by month, with the household's spending as a gray bar behind theirs; their categories; and the members list with the selected person highlighted and the others gray. Clicking a member opens their view | manual |

## Non-goals
- Changing how receipts are categorised or suggesting a category from OCR.
- Re-processing receipts that were already saved.

## Constraints
- One place defines the product scope (a shared helper); all product queries use it.
- Spending per member reuses the balance logic in `app/services/settlement.py` (no second copy of the share rules).
- The person view reuses `receipt_consumption` (settlement.py) for shares; the household view keeps its SQL path so its characterization tests (`tests/test_dashboard_api.py`) still pin it.
- Charts follow the dataviz rules: one axis, emphasis (one hue + gray) for "this person vs the rest", legends for two or more series, hover titles on every mark.
- Chart colours (validated with the dataviz palette validator, light surface): income `#00a888`, spending `#f47230` (CVD ΔE 11.1, normal ΔE 27.7); household context gray `#c9d3cc`. The previous pair (`#76b38c`/`#d89962`) failed CVD separation (ΔE 5.7). Both are below 3:1 contrast, so the trend chart has a "Show as table" view and hover titles.
