"""Bill splitting (spec: specs/bill-splitting/spec.md).

The split maths here are pure functions. Every amount they return is
produced by ``_allocate`` or checked to be whole cents, so shares always sum
exactly to the line total and rounding happens in one place.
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
    cents = int(total * 100)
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
        user_id: round_money(Decimal(sign * allocated[user_id]) / 100)
        for user_id in sorted(weights)
    }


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
