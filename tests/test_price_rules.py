"""Тесты твоей части: src/price_monitor/price_rules.py.

Эти тесты — и есть техническое задание. Менять их нельзя.
Запуск:
    .venv\\Scripts\\python.exe -m pytest tests\\test_price_rules.py -v

Пока функции не реализованы, тесты падают с NotImplementedError — это нормально.
Твоя цель: 63 passed (8 функций, 63 проверки с учётом параметров).
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from price_monitor.price_rules import (
    detect_price_label,
    gtin_check_digit,
    is_valid_barcode,
    normalize_barcode,
    normalize_money,
    parse_quantity_deal,
)


# ---------------------------------------------------------------------------
# Штрихкоды
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("4601234567893", "4601234567893"),
        ("4601-2345-67893", "4601234567893"),
        ("0460123456789", "0460123456789"),          # ведущий ноль сохраняется
        (" 460 123 456 789 3 ", "4601234567893"),
        ("46O1234567893", None),                     # буква O — не цифра
        ("1234567", None),                            # длина 7 недопустима
        ("", None),
        ("460123456789012345", None),                 # слишком длинный
    ],
)
def test_normalize_barcode(raw: str, expected: str | None) -> None:
    assert normalize_barcode(raw) == expected


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("460123456789", 3),
        ("4601234", 0),
        ("03600029145", 2),
        ("400638133393", 1),
    ],
)
def test_gtin_check_digit(body: str, expected: int) -> None:
    assert gtin_check_digit(body) == expected


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("4601234567893", True),
        ("4601234567890", False),   # неверная контрольная цифра
        ("46012340", True),         # EAN-8
        ("036000291452", True),     # UPC-A
        ("4006381333931", True),    # эталонный EAN-13
        ("12345670", True),         # EAN-8: контрольная цифра для 1234567 равна 0
        ("460123456789a", False),
        ("", False),
        ("1234567", False),
    ],
)
def test_is_valid_barcode(code: str, expected: bool) -> None:
    assert is_valid_barcode(code) is expected


# ---------------------------------------------------------------------------
# Деньги
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("129,90", Decimal("129.90")),
        ("129.90", Decimal("129.90")),
        ("129,9", Decimal("129.90")),
        ("129", Decimal("129.00")),
        ("1 299,90", Decimal("1299.90")),
        ("1\u00a0299,90", Decimal("1299.90")),
        ("129,90 \u20bd", Decimal("129.90")),
        ("129.90 руб.", Decimal("129.90")),
        ("1 299 руб. 50 коп.", Decimal("1299.50")),
        ("0", Decimal("0.00")),
    ],
)
def test_normalize_money(raw: str, expected: Decimal) -> None:
    assert normalize_money(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["12,345", "бесплатно", "-5", "1,2,3", "", "129 рублей 90"],
)
def test_normalize_money_rejects_garbage(raw: str) -> None:
    assert normalize_money(raw) is None


# ---------------------------------------------------------------------------
# Подписи на ценнике
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("Цена по карте", "card"),
        ("ЦЕНА ПО КАРТЕ 89,90", "card"),
        ("Клубная цена", "card"),
        ("Старая цена", "old"),
        ("Было 159,90", "old"),
        ("Акция", "promo"),
        ("Спецпредложение", "promo"),
        ("Цена за кг", "kg"),
        ("1 кг", "kg"),
        ("Обычная цена", "retail"),
        ("Розничная цена", "retail"),
        ("Цена без карты", "retail"),
        ("Скидка 20%", "discount"),
        ("Сыр Российский 45%", ""),
        ("ШК 4601234567893", ""),
        ("", ""),
    ],
)
def test_detect_price_label(line: str, expected: str) -> None:
    assert detect_price_label(line) == expected


# ---------------------------------------------------------------------------
# Акция «2 за 150»
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("2 за 150", (2, Decimal("150.00"))),
        ("3 шт. за 300,50", (3, Decimal("300.50"))),
        ("2 за 150 руб", (2, Decimal("150.00"))),
        ("150 за 2 шт", (2, Decimal("150.00"))),
        ("2 за 150,90", (2, Decimal("150.90"))),
    ],
)
def test_parse_quantity_deal(line: str, expected: tuple[int, Decimal]) -> None:
    assert parse_quantity_deal(line) == expected


@pytest.mark.parametrize("line", ["2 шт", "Скидка 20%", "150", "", "за 2"])
def test_parse_quantity_deal_rejects_plain_text(line: str) -> None:
    assert parse_quantity_deal(line) is None
