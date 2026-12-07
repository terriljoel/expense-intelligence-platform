"""Split maths, pure functions (spec R1-R5, specs/bill-splitting/spec.md)."""

import random
from decimal import Decimal
from uuid import UUID

import pytest

from app.services.split import (
    ShareInput,
    SplitValidationError,
    compute_bill_shares,
    compute_shares,
    payer_shares,
)

A, B, C = UUID(int=1), UUID(int=2), UUID(int=3)


def d(value: str) -> Decimal:
    return Decimal(value)


def shares(split_type: str, total: str, *inputs: ShareInput) -> dict[UUID, str]:
    result = compute_shares(split_type, d(total), inputs)
    return {user_id: str(amount) for user_id, amount in result.items()}


# R1: equal


def test_equal_split_gives_leftover_cents_in_ascending_user_order() -> None:
    assert shares("equal", "10.00", ShareInput(C), ShareInput(A), ShareInput(B)) == {
        A: "3.34",
        B: "3.33",
        C: "3.33",
    }


def test_equal_split_with_two_leftover_cents() -> None:
    assert shares("equal", "0.05", ShareInput(A), ShareInput(B), ShareInput(C)) == {
        A: "0.02",
        B: "0.02",
        C: "0.01",
    }


def test_equal_split_of_one_cent() -> None:
    assert shares("equal", "0.01", ShareInput(B), ShareInput(A)) == {
        A: "0.01",
        B: "0.00",
    }


def test_equal_split_ignores_input_values() -> None:
    assert shares("equal", "4.00", ShareInput(A, d("99")), ShareInput(B)) == {
        A: "2.00",
        B: "2.00",
    }


# R2: percentage


def test_percentage_split_uses_largest_remainder() -> None:
    assert shares(
        "percentage",
        "10.00",
        ShareInput(A, d("33.33")),
        ShareInput(B, d("33.33")),
        ShareInput(C, d("33.34")),
    ) == {A: "3.33", B: "3.33", C: "3.34"}


def test_percentage_ties_go_to_the_lowest_user_id() -> None:
    assert shares(
        "percentage", "0.01", ShareInput(B, d("50")), ShareInput(A, d("50"))
    ) == {A: "0.01", B: "0.00"}


def test_percentage_split_uneven() -> None:
    assert shares(
        "percentage", "20.00", ShareInput(A, d("75")), ShareInput(B, d("25"))
    ) == {A: "15.00", B: "5.00"}


@pytest.mark.parametrize(
    "values",
    [
        ("50", "49.99"),  # sums to 99.99
        ("50", "50.01"),  # sums to 100.01
        ("100", "0"),  # a zero share
        ("110", "-10"),  # a negative share
        ("33.333", "66.667"),  # more than two decimals
        ("100", None),  # missing value
    ],
)
def test_invalid_percentages_are_rejected(values: tuple[str, str | None]) -> None:
    inputs = [
        ShareInput(user, None if value is None else d(value))
        for user, value in zip((A, B), values, strict=True)
    ]
    with pytest.raises(SplitValidationError):
        compute_shares("percentage", d("10.00"), inputs)


# R3: fixed


def test_fixed_split_stores_the_given_amounts() -> None:
    assert shares(
        "fixed", "10.00", ShareInput(A, d("7.50")), ShareInput(B, d("2.5"))
    ) == {A: "7.50", B: "2.50"}


@pytest.mark.parametrize(
    ("total", "values"),
    [
        ("10.00", ("7.50", "2.49")),  # sum too small
        ("10.00", ("7.50", "2.51")),  # sum too large
        ("10.00", ("11.00", "-1.00")),  # wrong sign
        ("10.00", ("10.00", "0.00")),  # zero is not the line's sign
        ("10.00", ("7.505", "2.495")),  # more than two decimals
        ("-2.00", ("-1.00", "-0.99")),  # discount, wrong sum
        ("-2.00", ("-3.00", "1.00")),  # discount, wrong sign
        ("0.00", ("0.00", "0.00")),  # a zero line has no sign to keep
    ],
)
def test_invalid_fixed_amounts_are_rejected(
    total: str, values: tuple[str, str]
) -> None:
    inputs = [ShareInput(user, d(value)) for user, value in zip((A, B), values)]
    with pytest.raises(SplitValidationError):
        compute_shares("fixed", d(total), inputs)


def test_fixed_amount_is_required() -> None:
    with pytest.raises(SplitValidationError):
        compute_shares("fixed", d("1.00"), [ShareInput(A, d("1.00")), ShareInput(B)])


# R4: negative and zero lines


def test_discount_split_keeps_the_sign() -> None:
    assert shares("equal", "-10.00", ShareInput(A), ShareInput(B), ShareInput(C)) == {
        A: "-3.34",
        B: "-3.33",
        C: "-3.33",
    }
    assert shares(
        "percentage", "-1.00", ShareInput(A, d("70")), ShareInput(B, d("30"))
    ) == {A: "-0.70", B: "-0.30"}
    assert shares(
        "fixed", "-1.00", ShareInput(A, d("-0.25")), ShareInput(B, d("-0.75"))
    ) == {A: "-0.25", B: "-0.75"}


def test_zero_line_gets_zero_shares() -> None:
    assert shares("equal", "0.00", ShareInput(A), ShareInput(B)) == {
        A: "0.00",
        B: "0.00",
    }
    assert shares(
        "percentage", "0.00", ShareInput(A, d("60")), ShareInput(B, d("40"))
    ) == {A: "0.00", B: "0.00"}


# Beneficiary list (R9, the maths part)


def test_duplicate_beneficiaries_are_rejected() -> None:
    with pytest.raises(SplitValidationError):
        compute_shares("equal", d("1.00"), [ShareInput(A), ShareInput(A)])


def test_no_beneficiaries_is_rejected() -> None:
    with pytest.raises(SplitValidationError):
        compute_shares("equal", d("1.00"), [])


def test_unknown_split_type_is_rejected() -> None:
    with pytest.raises(SplitValidationError):
        compute_shares("halves", d("1.00"), [ShareInput(A)])


def test_line_total_must_be_whole_cents() -> None:
    with pytest.raises(SplitValidationError):
        compute_shares("equal", d("1.005"), [ShareInput(A)])


# R5: unsplit lines go to the payers pro rata


def test_single_payer_gets_the_whole_line() -> None:
    assert payer_shares(d("4.99"), [(A, d("20.00"))]) == {A: d("4.99")}


def test_payers_share_in_proportion_to_their_payments() -> None:
    assert payer_shares(d("1.00"), [(A, d("6.00")), (B, d("4.00"))]) == {
        A: d("0.60"),
        B: d("0.40"),
    }


def test_payer_with_several_payments_is_counted_once() -> None:
    assert payer_shares(
        d("0.03"), [(B, d("1.00")), (A, d("1.00")), (B, d("1.00"))]
    ) == {A: d("0.01"), B: d("0.02")}


def test_payer_shares_of_a_discount_and_ties() -> None:
    assert payer_shares(d("-0.01"), [(B, d("5.00")), (A, d("5.00"))]) == {
        A: d("-0.01"),
        B: d("0.00"),
    }


def test_no_payers_means_no_shares() -> None:
    assert payer_shares(d("5.00"), []) == {}


# Invariant: shares always sum exactly to the line total


def test_shares_always_sum_to_the_line_total() -> None:
    rng = random.Random(20261207)
    users = [UUID(int=n) for n in range(1, 8)]
    for _ in range(500):
        total = Decimal(rng.randint(-50_000, 50_000)) / 100
        members = rng.sample(users, rng.randint(1, len(users)))

        equal = compute_shares("equal", total, [ShareInput(u) for u in members])
        assert sum(equal.values()) == total
        assert max(equal.values()) - min(equal.values()) <= Decimal("0.01")

        cuts = sorted(rng.sample(range(1, 10_000), len(members) - 1))
        bounds = [0, *cuts, 10_000]
        percentages = [
            Decimal(high - low) / 100 for low, high in zip(bounds, bounds[1:])
        ]
        by_percent = compute_shares(
            "percentage",
            total,
            [ShareInput(u, p) for u, p in zip(members, percentages)],
        )
        assert sum(by_percent.values()) == total

        payments = [(u, Decimal(rng.randint(1, 10_000)) / 100) for u in members]
        assert sum(payer_shares(total, payments).values()) == total


# R7: whole-bill split


L1, L2, L3 = UUID(int=101), UUID(int=102), UUID(int=103)


def bill(
    split_type: str, lines: dict[UUID, str], *inputs: ShareInput
) -> dict[UUID, dict[UUID, str]]:
    result = compute_bill_shares(
        split_type, {line: d(total) for line, total in lines.items()}, inputs
    )
    return {
        line: {user: str(amount) for user, amount in line_shares.items()}
        for line, line_shares in result.items()
    }


def test_whole_bill_fixed_amounts_against_the_bill_total() -> None:
    # A EUR 30 receipt: A owes 12, B owes 18.
    assert bill(
        "fixed",
        {L1: "10.00", L2: "15.00", L3: "5.00"},
        ShareInput(A, d("12.00")),
        ShareInput(B, d("18.00")),
    ) == {
        L1: {A: "4.00", B: "6.00"},
        L2: {A: "6.00", B: "9.00"},
        L3: {A: "2.00", B: "3.00"},
    }


def test_whole_bill_totals_are_exact_where_per_line_rounding_is_not() -> None:
    # Per line, every 0.01 would go to A; across the bill A gets 0.02, B 0.01.
    result = bill(
        "equal", {L1: "0.01", L2: "0.01", L3: "0.01"}, ShareInput(A), ShareInput(B)
    )
    assert [result[line] for line in (L1, L2, L3)] == [
        {A: "0.01", B: "0.00"},
        {A: "0.01", B: "0.00"},
        {A: "0.00", B: "0.01"},
    ]


def test_whole_bill_percentage_with_a_discount_line() -> None:
    assert bill(
        "percentage",
        {L1: "20.00", L2: "-2.00"},
        ShareInput(A, d("50")),
        ShareInput(B, d("50")),
    ) == {L1: {A: "10.00", B: "10.00"}, L2: {A: "-1.00", B: "-1.00"}}


@pytest.mark.parametrize(
    ("lines", "values"),
    [
        ({L1: "10.00", L2: "5.00"}, ("10.00", "4.99")),  # does not sum to 15.00
        ({L1: "10.00", L2: "-10.00"}, ("1.00", "-1.00")),  # a 0.00 bill
        ({L1: "10.00"}, ("10.00", "0.00")),  # zero amount
        ({L1: "10.005"}, ("5.00", "5.00")),  # line not in cents
    ],
)
def test_invalid_whole_bill_fixed_splits_are_rejected(
    lines: dict[UUID, str], values: tuple[str, str]
) -> None:
    with pytest.raises(SplitValidationError):
        compute_bill_shares(
            "fixed",
            {line: d(total) for line, total in lines.items()},
            [ShareInput(user, d(value)) for user, value in zip((A, B), values)],
        )


def test_whole_bill_needs_lines() -> None:
    with pytest.raises(SplitValidationError):
        compute_bill_shares("equal", {}, [ShareInput(A)])


def test_whole_bill_shares_reconcile_both_ways() -> None:
    rng = random.Random(7122026)
    users = [UUID(int=n) for n in range(1, 6)]
    for _ in range(300):
        lines = {
            UUID(int=1000 + n): Decimal(rng.randint(-3_000, 20_000)) / 100
            for n in range(rng.randint(1, 12))
        }
        bill_total = sum(lines.values(), Decimal(0))
        members = rng.sample(users, rng.randint(1, len(users)))
        split_type = rng.choice(["equal", "percentage", "fixed"])
        if split_type == "equal":
            inputs = [ShareInput(u) for u in members]
        elif split_type == "percentage":
            cuts = sorted(rng.sample(range(1, 10_000), len(members) - 1))
            bounds = [0, *cuts, 10_000]
            inputs = [
                ShareInput(u, Decimal(high - low) / 100)
                for u, low, high in zip(members, bounds, bounds[1:])
            ]
        else:
            if bill_total == 0 or abs(bill_total) * 100 < len(members):
                continue
            targets = compute_shares(
                "equal", bill_total, [ShareInput(u) for u in members]
            )
            inputs = [ShareInput(u, targets[u]) for u in members]

        result = compute_bill_shares(split_type, lines, inputs)
        expected_totals = compute_shares(split_type, bill_total, inputs)
        weights = {
            s.user_id: Decimal(1) if s.value is None else abs(s.value) for s in inputs
        }
        weight_sum = sum(weights.values())

        for line, total in lines.items():
            assert sum(result[line].values()) == total
            for user, amount in result[line].items():
                exact = total * weights[user] / weight_sum
                assert abs(amount - exact) < Decimal("0.01")
                assert amount * total >= 0  # never the opposite sign
        for user in members:
            assert sum(result[line][user] for line in lines) == expected_totals[user]
