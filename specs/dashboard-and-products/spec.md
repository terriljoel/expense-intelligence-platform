# Spec: Spending per member, product scope, discounts

Status: Implemented, awaiting manual check of D2 and D4 (2026-12-07)   ·   Owner: project owner   ·   Date: 2026-12-07
Source: user request 2026-12-07.

## Problem & goal
1. The dashboard shows household totals only; the user wants each person's spending, highest first, with guests optional.
2. Rent, utilities and other bills count as "products" (recurring templates create product lines), so they appear in Product Insights and the dashboard's top items.
3. A discount line cannot be entered: the form sends the positive amount the user types, and discounts must be negative (422).
4. OCR keeps discounts printed under an item ("Rabatt 0,50-") as a separate line, often read as a positive amount, so the receipt does not balance.

## Decisions (user, 2026-12-07)
- A member's spending = **their share** (bill-splitting shares; unsplit lines go to the payers pro rata, as in balances).
- Products = **product lines** (never discount, fee, tax, deposit, adjustment) on receipts **outside** the bill categories `rent, utilities, health_insurance, university_fees, subscriptions, transport, travel`. Groceries, shopping, dining and **other** count.
- OCR discounts under an item are **merged into that item** (its total is reduced).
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

## Non-goals
- Changing how receipts are categorised or suggesting a category from OCR.
- Re-processing receipts that were already saved.

## Constraints
- One place defines the product scope (a shared helper); all product queries use it.
- Spending per member reuses the balance logic in `app/services/settlement.py` (no second copy of the share rules).
