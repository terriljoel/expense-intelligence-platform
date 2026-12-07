"""Characterization: stored merchant keys keep punctuation (audit X4).

Merchant keys are persisted and unique per household, so they must not drift
towards ``normalize_text`` (which strips punctuation).
"""

import pytest

from app.services.merchant import normalize_merchant_address, normalize_merchant_name


@pytest.mark.parametrize(
    ("raw", "key"),
    [
        ("  REWE  Markt ", "rewe markt"),
        ("ALDI-Süd", "aldi-süd"),
        ("Müller & Söhne", "müller & söhne"),
        ("Lidl GmbH & Co. KG", "lidl gmbh & co. kg"),
        ("ﬁliale Nr. 12", "filiale nr. 12"),
        ("Café 500 G", "café 500 g"),
        ("\uff32\uff25\uff37\uff25 Markt", "rewe markt"),
    ],
)
def test_merchant_name_key(raw: str, key: str) -> None:
    assert normalize_merchant_name(raw) == key


@pytest.mark.parametrize(
    ("raw", "key"),
    [
        (None, ""),
        ("", ""),
        ("Hauptstr. 5,\t38100  Braunschweig", "hauptstr. 5, 38100 braunschweig"),
    ],
)
def test_merchant_address_key(raw: str | None, key: str) -> None:
    assert normalize_merchant_address(raw) == key
