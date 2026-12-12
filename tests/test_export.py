"""Тесты Excel-отчёта: листы, колонки, текстовый ШК, числовые цены."""

from __future__ import annotations

from decimal import Decimal
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook

from price_monitor.export import ExcelReportBuilder
from price_monitor.models import ParsedPriceTag, SecondPriceType


def _seed(db):
    batch_id = db.create_batch("Пятёрочка", "Ленина, 10", "2026-12-12")
    confirmed_photo, _ = db.add_photo(
        batch_id, "confirmed.jpg", "originals/confirmed.jpg", "sum-1", 300, 200
    )
    obs_id = db.save_observation(
        confirmed_photo,
        ParsedPriceTag(
            barcode="0460123456786",
            barcode_source="decoder",
            name="Батон нарезной 400 г",
            retail_price=Decimal("39.90"),
            second_price=None,
            second_price_type=SecondPriceType.NONE,
            price_unit="шт",
            reasons=[],
        ),
        engine_name="fake",
        engine_version="1",
    )
    db.confirm_observation(
        obs_id,
        {
            "barcode": "0460123456786",
            "name": "Батон нарезной 400 г",
            "retail_price": Decimal("39.90"),
            "second_price": None,
            "second_price_type": SecondPriceType.NONE,
            "second_price_condition": "",
            "price_unit": "шт",
            "old_price": None,
        },
    )

    pending_photo, _ = db.add_photo(
        batch_id, "pending.jpg", "originals/pending.jpg", "sum-2", 300, 200
    )
    db.save_observation(
        pending_photo,
        ParsedPriceTag(
            barcode=None,
            name="Молоко 3,2%",
            retail_price=Decimal("89.90"),
            reasons=["ШК не найден — введите вручную"],
        ),
    )
    return batch_id


def test_result_sheet_has_exactly_four_columns(db) -> None:
    batch_id = _seed(db)
    data = ExcelReportBuilder(db).build_bytes(batch_id)
    workbook = load_workbook(BytesIO(data))
    assert workbook.sheetnames == ["Результат", "Контекст", "На проверку", "Партия"]

    sheet = workbook["Результат"]
    assert [cell.value for cell in sheet[1]] == [
        "ШК",
        "Наименование",
        "Розничная цена",
        "Акционная / вторая цена",
    ]
    assert sheet.freeze_panes == "A2"
    assert sheet.auto_filter.ref.startswith("A1:D")

    assert sheet["A2"].value == "0460123456786"
    assert sheet["A2"].number_format == "@"
    assert sheet["C2"].value == 39.9
    assert sheet["C2"].number_format == "0.00"
    assert sheet["D2"].value is None
    assert sheet.max_row == 2


def test_pending_sheet_keeps_unconfirmed_and_reasons(db) -> None:
    batch_id = _seed(db)
    data = ExcelReportBuilder(db).build_bytes(batch_id)
    workbook = load_workbook(BytesIO(data))
    sheet = workbook["На проверку"]
    assert sheet.max_row == 2
    assert sheet["A2"].value == "pending.jpg"
    assert "ШК не найден" in sheet["G2"].value
    assert sheet["C2"].number_format == "@"


def test_context_sheet_links_row_to_photo(db) -> None:
    batch_id = _seed(db)
    workbook = load_workbook(BytesIO(ExcelReportBuilder(db).build_bytes(batch_id)))
    sheet = workbook["Контекст"]
    assert sheet.max_row == 2
    assert sheet["A2"].value == 2
    assert sheet["D2"].value == "Пятёрочка"
    assert sheet["L2"].value == "confirmed.jpg"
    assert sheet["H2"].value == "шт"


def test_batch_sheet_has_statistics(db) -> None:
    batch_id = _seed(db)
    workbook = load_workbook(BytesIO(ExcelReportBuilder(db).build_bytes(batch_id)))
    sheet = workbook["Партия"]
    values = {sheet.cell(row=row, column=1).value: sheet.cell(row=row, column=2).value
              for row in range(2, sheet.max_row + 1)}
    assert values["Всего фотографий"] == 2
    assert values["Подтверждённых строк"] == 1
    assert values["Фото: На проверке"] == 1


def test_save_to_file(db, tmp_path) -> None:
    batch_id = _seed(db)
    path = ExcelReportBuilder(db).save_to_file(batch_id, folder=tmp_path)
    assert isinstance(path, Path)
    assert path.exists() and path.suffix == ".xlsx"
    assert path.stat().st_size > 1000
