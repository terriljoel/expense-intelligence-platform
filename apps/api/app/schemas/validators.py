"""Shared field normalisers for Pydantic validators; raise ValueError on bad input."""


def normalize_email(value: str) -> str:
    cleaned = value.strip().casefold()
    if "@" not in cleaned:
        raise ValueError("Enter a valid email address")
    return cleaned


def normalize_currency_code(value: str) -> str:
    cleaned = value.strip().upper()
    if len(cleaned) != 3 or not cleaned.isalpha():
        raise ValueError("Currency must be a three-letter code")
    return cleaned
