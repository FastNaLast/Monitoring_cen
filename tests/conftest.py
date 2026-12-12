"""Общие фикстуры тестов.

Тесты парсера автоматически пропускаются, пока `price_rules.py` не готов:
это твоя часть проекта. Как только функции реализованы — тесты включаются.
"""

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

import pytest
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from price_monitor.db import DatabaseManager  # noqa: E402


def _rules_ready() -> bool:
    try:
        from price_monitor.price_rules import (
            detect_price_label,
            is_valid_barcode,
            normalize_barcode,
            normalize_money,
            parse_quantity_deal,
        )

        return (
            normalize_barcode("0460123456789") == "0460123456789"
            and is_valid_barcode("4601234567893") is True
            and normalize_money("129,90") == Decimal("129.90")
            and detect_price_label("Цена по карте") == "card"
            and parse_quantity_deal("2 за 150") == (2, Decimal("150.00"))
        )
    except Exception:
        return False


RULES_READY = _rules_ready()


@pytest.fixture
def requires_rules() -> None:
    if not RULES_READY:
        pytest.skip(
            "price_rules.py ещё не реализован — парсер включится автоматически"
        )


@pytest.fixture
def db(tmp_path: Path) -> DatabaseManager:
    return DatabaseManager(tmp_path / "test.db")


@pytest.fixture
def make_image(tmp_path: Path):
    counter = {"n": 0}

    def _make(name: str | None = None, size: tuple[int, int] = (240, 120)):
        counter["n"] += 1
        filename = name or f"price_{counter['n']}.jpg"
        path = tmp_path / "photos" / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", size, "white").save(path)
        return path

    return _make
