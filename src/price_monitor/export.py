"""Формирование Excel-отчёта через openpyxl.

Структура файла описана в разделе 3 ТЗ:
  * «Результат» — ровно четыре колонки, только подтверждённые строки;
  * «Контекст» — служебные данные, объясняющие каждую строку;
  * «На проверку» — всё, что не подтверждено, с причинами;
  * «Партия» — параметры обхода и статистика.

ШК всегда пишется текстом, чтобы не потерять ведущие нули.
"""

from __future__ import annotations

import json
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Any, Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .config import EXPORTS_DIR, now_local
from .db import DatabaseManager
from .models import SecondPriceType, parse_decimal

RESULT_HEADERS = ["ШК", "Наименование", "Розничная цена", "Акционная / вторая цена"]

CONTEXT_HEADERS = [
    "Номер строки",
    "ID наблюдения",
    "Партия",
    "Конкурент",
    "Магазин",
    "Дата наблюдения",
    "Валюта",
    "Единица цены",
    "Тип второй цены",
    "Условия второй цены",
    "Видимая старая цена",
    "Имя фото",
    "Область ценника",
    "Способ получения ШК",
    "Дата подтверждения",
]

REVIEW_HEADERS = [
    "Имя фото",
    "Статус",
    "ШК",
    "Наименование",
    "Розничная цена",
    "Вторая цена",
    "Причины проверки",
    "Ошибка обработки",
    "Распознанный текст",
]

HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
HEADER_FONT = Font(bold=True, color="FFFFFF", size=11)
THIN = Side(style="thin", color="D9D9D9")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
MONEY_FORMAT = "0.00"
TEXT_FORMAT = "@"


class ExcelReportBuilder:
    """Собирает один .xlsx из данных выбранной партии."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    # ------------------------------------------------------------------
    def build_bytes(self, batch_id: int) -> bytes:
        workbook = self._build_workbook(batch_id)
        stream = BytesIO()
        workbook.save(stream)
        return stream.getvalue()

    def save_to_file(self, batch_id: int, folder: Path = EXPORTS_DIR) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        batch = self.db.get_batch(batch_id)
        stamp = now_local().strftime("%Y%m%d_%H%M")
        prefix = _slug(batch.competitor) if batch else "batch"
        path = folder / f"monitoring_{prefix}_{batch_id}_{stamp}.xlsx"
        path.write_bytes(self.build_bytes(batch_id))
        return path

    # ------------------------------------------------------------------
    def _build_workbook(self, batch_id: int) -> Workbook:
        batch = self.db.get_batch(batch_id)
        if batch is None:
            raise ValueError(f"Партия {batch_id} не найдена")

        confirmed = self.db.observations_for_export(batch_id, only_status="confirmed")
        pending = self.db.pending_rows(batch_id)
        stats = self.db.stats(batch_id)

        workbook = Workbook()
        result_sheet = workbook.active
        result_sheet.title = "Результат"
        self._fill_result(result_sheet, confirmed)

        context_sheet = workbook.create_sheet("Контекст")
        self._fill_context(context_sheet, confirmed)

        review_sheet = workbook.create_sheet("На проверку")
        self._fill_review(review_sheet, pending)

        batch_sheet = workbook.create_sheet("Партия")
        self._fill_batch(batch_sheet, batch, stats, len(confirmed))
        return workbook

    # ------------------------------------------------------------------
    def _fill_result(self, ws, rows: list[dict[str, Any]]) -> None:
        ws.append(RESULT_HEADERS)
        self._style_header(ws, 1, len(RESULT_HEADERS))

        for row in rows:
            barcode = row.get("barcode") or ""
            ws.append(
                [
                    str(barcode),
                    row.get("name") or "",
                    _as_float(row.get("retail_price")),
                    _as_float(row.get("second_price")),
                ]
            )
            excel_row = ws.max_row
            barcode_cell = ws.cell(row=excel_row, column=1)
            barcode_cell.number_format = TEXT_FORMAT
            barcode_cell.alignment = Alignment(horizontal="left")
            for column in (3, 4):
                ws.cell(row=excel_row, column=column).number_format = MONEY_FORMAT

        widths = {1: 18, 2: 60, 3: 16, 4: 26}
        for column, width in widths.items():
            ws.column_dimensions[get_column_letter(column)].width = width
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:D{max(ws.max_row, 1)}"
        ws.sheet_view.showGridLines = False

    def _fill_context(self, ws, rows: list[dict[str, Any]]) -> None:
        ws.append(CONTEXT_HEADERS)
        self._style_header(ws, 1, len(CONTEXT_HEADERS))
        for index, row in enumerate(rows):
            ws.append(
                [
                    index + 2,
                    row["id"],
                    row["batch_id"],
                    row["competitor"],
                    row["store"],
                    row["observed_on"],
                    row["currency"],
                    row.get("price_unit") or "шт",
                    SecondPriceType(row.get("second_price_type") or "none").label,
                    row.get("second_price_condition") or "",
                    _as_float(row.get("old_price")),
                    row.get("filename") or "",
                    "весь кадр",
                    "штрихкод" if row.get("barcode_source") == "decoder" else "цифры на ценнике",
                    row.get("confirmed_at") or "",
                ]
            )
            ws.cell(row=ws.max_row, column=11).number_format = MONEY_FORMAT
            ws.cell(row=ws.max_row, column=2).number_format = TEXT_FORMAT
        self._finish_sheet(ws, CONTEXT_HEADERS)
        for column, width in enumerate(
            [12, 14, 10, 18, 24, 16, 10, 12, 16, 24, 18, 32, 16, 24, 22], start=1
        ):
            ws.column_dimensions[get_column_letter(column)].width = width

    def _fill_review(self, ws, rows: list[dict[str, Any]]) -> None:
        ws.append(REVIEW_HEADERS)
        self._style_header(ws, 1, len(REVIEW_HEADERS))
        for row in rows:
            reasons = _read_json_list(row.get("reasons_json"))
            if row.get("photo_error"):
                reasons.insert(0, row["photo_error"])
            ws.append(
                [
                    row.get("filename") or "",
                    _photo_status_label(row.get("photo_status")),
                    row.get("barcode") or "",
                    row.get("name") or "",
                    _as_float(row.get("retail_price")),
                    _as_float(row.get("second_price")),
                    "; ".join(reasons),
                    row.get("photo_error") or "",
                    (row.get("raw_text") or "")[:2000],
                ]
            )
            ws.cell(row=ws.max_row, column=3).number_format = TEXT_FORMAT
            for column in (5, 6):
                ws.cell(row=ws.max_row, column=column).number_format = MONEY_FORMAT
        self._finish_sheet(ws, REVIEW_HEADERS)
        for column, width in enumerate([32, 18, 18, 40, 14, 14, 60, 36, 60], start=1):
            ws.column_dimensions[get_column_letter(column)].width = width

    def _fill_batch(self, ws, batch, stats: dict[str, Any], confirmed_count: int) -> None:
        statuses = stats.get("by_status", {})
        labels = {
            "queued": "В очереди",
            "processing": "Распознаётся",
            "review": "На проверке",
            "confirmed": "Подтверждено",
            "error": "Ошибка",
            "reshoot": "Нужна пересъёмка",
            "excluded": "Исключено",
        }
        ws.append(["Параметр", "Значение"])
        self._style_header(ws, 1, 2)
        rows: list[tuple[str, Any]] = [
            ("Конкурент", batch.competitor),
            ("Магазин", batch.store),
            ("Дата наблюдения", batch.observed_on),
            ("Валюта", batch.currency),
            ("Дата выгрузки", now_local().strftime("%d.%m.%Y %H:%M (UTC+5)")),
            ("Всего фотографий", stats.get("total", 0)),
            ("Подтверждённых строк", confirmed_count),
        ]
        for status, count in statuses.items():
            rows.append((f"Фото: {labels.get(status, status)}", count))
        rows.append(("Примечание", batch.note or ""))
        for key, value in rows:
            ws.append([key, value])
        self._finish_sheet(ws, ["Параметр", "Значение"])
        ws.column_dimensions["A"].width = 34
        ws.column_dimensions["B"].width = 50

    # ------------------------------------------------------------------
    @staticmethod
    def _style_header(ws, row: int, columns: int) -> None:
        for column in range(1, columns + 1):
            cell = ws.cell(row=row, column=column)
            cell.fill = HEADER_FILL
            cell.font = HEADER_FONT
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = BORDER
        ws.row_dimensions[row].height = 28

    @staticmethod
    def _finish_sheet(ws, headers: list[str]) -> None:
        if ws.max_row < 1:
            return
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(ws.max_row, 1)}"
        ws.sheet_view.showGridLines = False
        for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
            for cell in row:
                cell.border = BORDER
                cell.alignment = Alignment(vertical="top", wrap_text=True)


# ----------------------------------------------------------------------
def _as_float(value: Any) -> Optional[float]:
    decimal = parse_decimal(value)
    return float(decimal) if decimal is not None else None


def _read_json_list(value: Any) -> list[str]:
    try:
        data = json.loads(value or "[]")
        return [str(item) for item in data]
    except (json.JSONDecodeError, TypeError):
        return []


def _photo_status_label(value: Optional[str]) -> str:
    return {
        "queued": "В очереди",
        "processing": "Распознаётся",
        "review": "На проверке",
        "confirmed": "Подтверждено",
        "error": "Ошибка",
        "reshoot": "Нужна пересъёмка",
        "excluded": "Исключено",
    }.get(value or "", value or "")


def _slug(value: str) -> str:
    safe = "".join(ch if ch.isalnum() else "_" for ch in value)[:30]
    return safe.strip("_") or "shop"
