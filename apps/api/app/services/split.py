"""Bill splitting (spec: specs/bill-splitting/spec.md).

The split maths here are pure functions. They work in whole cents and turn
cents back into money only in ``_from_cents``, so shares always sum exactly
and rounding happens in one place.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from math import floor
from uuid import UUID

from app.services.money import round_money

SPLIT_TYPES = ("equal", "percentage", "fixed")
HUNDRED_PERCENT = Decimal("100")


class SplitValidationError(Exception):
    """The requested split is not valid for the line (maps to HTTP 422)."""


@dataclass(frozen=True)
class ShareInput:
    """One beneficiary: a percentage or fixed amount, or None for equal."""

    user_id: UUID
    value: Decimal | None = None


def compute_shares(
    split_type: str, line_total: Decimal, inputs: Sequence[ShareInput]
) -> dict[UUID, Decimal]:
    """Return each beneficiary's share; the shares sum exactly to ``line_total``.

    Leftover cents go by largest remainder, ties to the lowest ``user_id``
    (spec R1-R4). Raises ``SplitValidationError`` for an invalid split.
    """
    if split_type not in SPLIT_TYPES:
        raise SplitValidationError(f"Unknown split type: {split_type}")
    if not _is_cents(line_total):
        raise SplitValidationError("Line total must be in whole cents")
    if not inputs:
        raise SplitValidationError("A split needs at least one beneficiary")
    user_ids = [share.user_id for share in inputs]
    if len(set(user_ids)) != len(user_ids):
        raise SplitValidationError("A beneficiary can appear only once")

    if split_type == "equal":
        return _allocate(line_total, {user_id: Fraction(1) for user_id in user_ids})
    values = _required_values(inputs)
    if split_type == "percentage":
        _check_percentages(values)
        return _allocate(line_total, {u: Fraction(v) for u, v in values.items()})
    _check_fixed_amounts(line_total, values)
    return {user_id: round_money(values[user_id]) for user_id in sorted(values)}


def compute_bill_shares(
    split_type: str,
    line_totals: Mapping[UUID, Decimal],
    inputs: Sequence[ShareInput],
) -> dict[UUID, dict[UUID, Decimal]]:
    """Spread a whole-bill split over the lines: ``{line_id: {user_id: share}}``.

    Each member's shares across the lines sum exactly to their share of the
    bill total (``compute_shares`` on the bill total, so fixed amounts must
    sum to it), each line's shares sum exactly to its total, and every share
    is within 0.01 of its exact proportion (spec R7).
    """
    if not line_totals:
        raise SplitValidationError("The receipt has no lines to split")
    if not all(_is_cents(total) for total in line_totals.values()):
        raise SplitValidationError("Line totals must be in whole cents")
    bill_total = sum(line_totals.values(), Decimal(0))
    targets = compute_shares(split_type, bill_total, inputs)
    # Equal weighs everyone 1; percentage and fixed weigh by the entered
    # value (compute_shares has checked that each one is present).
    weights = {
        share.user_id: Fraction(abs(share.value or Decimal(0)))
        if split_type != "equal"
        else Fraction(1)
        for share in inputs
    }
    users = sorted(weights)
    weight_sum = sum(weights.values(), Fraction(0))

    # Start every share at the floor of its exact proportion, then hand out
    # each line's leftover cents to the members furthest below their bill
    # target (Ryser's greedy; ties: larger remainder, then lower user_id).
    missing = {user_id: _to_cents(targets[user_id]) for user_id in users}
    rows: dict[UUID, tuple[dict[UUID, Fraction], dict[UUID, int]]] = {}
    for line_id, total in line_totals.items():
        exact = {u: _to_cents(total) * weights[u] / weight_sum for u in users}
        floors = {u: floor(value) for u, value in exact.items()}
        for user_id in users:
            missing[user_id] -= floors[user_id]
        rows[line_id] = (exact, floors)
    for line_id, (exact, allocated) in rows.items():
        leftover = _to_cents(line_totals[line_id]) - sum(allocated.values())
        ranked = sorted(users, key=lambda u: (-missing[u], allocated[u] - exact[u], u))
        for user_id in ranked[:leftover]:
            allocated[user_id] += 1
            missing[user_id] -= 1
    if any(missing.values()):  # impossible if the maths above is right
        raise RuntimeError("Whole-bill split did not reconcile")
    return {
        line_id: {u: _from_cents(allocated[u]) for u in users}
        for line_id, (_, allocated) in rows.items()
    }


def payer_shares(
    line_total: Decimal, payments: Iterable[tuple[UUID, Decimal]]
) -> dict[UUID, Decimal]:
    """Assign an unsplit line to the payers in proportion to what each paid (R5).

    A member with several payments counts once with their total. No
    payments means no shares.
    """
    paid: dict[UUID, Decimal] = defaultdict(Decimal)
    for user_id, amount in payments:
        paid[user_id] += amount
    if not paid:
        return {}
    return _allocate(line_total, {u: Fraction(amount) for u, amount in paid.items()})


def _allocate(total: Decimal, weights: Mapping[UUID, Fraction]) -> dict[UUID, Decimal]:
    """Largest-remainder allocation of ``total`` in cents, by positive weights."""
    cents = _to_cents(total)
    sign = -1 if cents < 0 else 1
    magnitude = abs(cents)
    weight_sum = sum(weights.values(), Fraction(0))
    exact = {u: magnitude * weight / weight_sum for u, weight in weights.items()}
    allocated = {u: floor(value) for u, value in exact.items()}
    leftover = magnitude - sum(allocated.values())
    by_remainder = sorted(weights, key=lambda u: (allocated[u] - exact[u], u))
    for user_id in by_remainder[:leftover]:
        allocated[user_id] += 1
    return {
        user_id: _from_cents(sign * allocated[user_id]) for user_id in sorted(weights)
    }


def _to_cents(value: Decimal) -> int:
    return int(value * 100)


def _from_cents(cents: int) -> Decimal:
    return round_money(Decimal(cents) / 100)


def _is_cents(value: Decimal) -> bool:
    return round_money(value) == value


def _required_values(inputs: Sequence[ShareInput]) -> dict[UUID, Decimal]:
    values: dict[UUID, Decimal] = {}
    for share in inputs:
        if share.value is None:
            raise SplitValidationError("Every beneficiary needs a value")
        if not _is_cents(share.value):
            raise SplitValidationError("Values may have at most two decimals")
        values[share.user_id] = share.value
    return values


def _check_percentages(values: Mapping[UUID, Decimal]) -> None:
    if any(value <= 0 for value in values.values()):
        raise SplitValidationError("Each percentage must be greater than 0")
    if sum(values.values()) != HUNDRED_PERCENT:
        raise SplitValidationError("Percentages must add up to exactly 100")


def _check_fixed_amounts(line_total: Decimal, values: Mapping[UUID, Decimal]) -> None:
    if line_total == 0:
        raise SplitValidationError("A zero line cannot be split by fixed amounts")
    positive = line_total > 0
    if any((value > 0) != positive or value == 0 for value in values.values()):
        raise SplitValidationError("Each fixed amount must have the line's sign")
    if sum(values.values()) != line_total:
        raise SplitValidationError("Fixed amounts must add up to the line total")
