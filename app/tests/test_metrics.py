from __future__ import annotations

from ocrbench.metrics import extract_amount, parse_amount


def test_parse_amount_formats():
    assert parse_amount("12.34") == 12.34
    assert parse_amount("$1,234.50") == 1234.50
    assert parse_amount("46.636") == 46.636
    assert parse_amount("(12.00)") == -12.00
    assert parse_amount("not-a-number") is None
    assert parse_amount(None) is None


def test_parse_amount_list_values():
    # Some fields repeat the same value as a list; identical
    # repeats collapse, differing entries are ambiguous and refused.
    assert parse_amount(["46.636", "46.636"]) == 46.636
    assert parse_amount(["1.00", "2.00"]) is None


def test_extract_amount_uses_keyword_anchor():
    text = "ITEM 3.00\nSUB TOTAL 46.636\nTAX 4.664\nTOTAL 51.300"
    assert extract_amount(text, "total") == 51.30
    assert extract_amount(text, "subtotal") == 46.636
    assert extract_amount(text, "tax") == 4.664


def test_extract_amount_ignores_unlabelled_amounts():
    assert extract_amount("WIDGET 9.99\nTOTAL DUE 5.00", "tax") is None
