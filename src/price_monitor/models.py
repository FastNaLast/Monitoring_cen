"""Доменные модели и перечисления проекта.

Модели намеренно «тонкие»: они только описывают данные и не знают,
как они хранятся или отображаются.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Any, Optional


class PhotoStatus(str, Enum):
    """Статусы обработки фотографии (раздел 2 ТЗ)."""

    QUEUED = "queued"
    PROCESSING = "processing"
    REVIEW = "review"
    CONFIRMED = "confirmed"
    ERROR = "error"
    RESHOOT = "reshoot"
    EXCLUDED = "excluded"

    @property
    def label(self) -> str:
        return {
            PhotoStatus.QUEUED: "В очереди",
            PhotoStatus.PROCESSING: "Распознаётся",
            PhotoStatus.REVIEW: "На проверке",
            PhotoStatus.CONFIRMED: "Подтверждено",
            PhotoStatus.ERROR: "Ошибка",
            PhotoStatus.RESHOOT: "Нужна пересъёмка",
            PhotoStatus.EXCLUDED: "Исключено",
        }[self]


class SecondPriceType(str, Enum):
    """Тип второй (специальной) цены (раздел 3 ТЗ)."""

    NONE = "none"
    PROMO = "promo"
    CARD = "card"
    QUANTITY = "quantity"
    OTHER = "other"

    @property
    def label(self) -> str:
        return {
            SecondPriceType.NONE: "—",
            SecondPriceType.PROMO: "Акция",
            SecondPriceType.CARD: "По карте",
            SecondPriceType.QUANTITY: "За количество",
            SecondPriceType.OTHER: "Другая",
        }[self]


@dataclass(frozen=True)
class Batch:
    """Обход: один конкурент, один магазин, одна дата наблюдения."""

    id: int
    competitor: str
    store: str
    observed_on: str
    currency: str = "RUB"
    created_at: str = ""
    note: str = ""


@dataclass(frozen=True)
class Photo:
    """Фотография ценника внутри партии."""

    id: int
    batch_id: int
    filename: str
    stored_path: str
    checksum: str
    status: PhotoStatus
    error: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    created_at: str = ""


@dataclass(frozen=True)
class PriceCandidate:
    """Кандидат в цену, найденный на ценнике.

    Нужен, чтобы не терять спорные числа: они попадают в служебные
    данные и в лист «На проверку», а не молча превращаются в цену.
    """

    value: Decimal
    role: str                      # retail / card / promo / quantity / old / kg / unknown
    raw: str = ""
    line: str = ""
    label: str = ""
    quantity: Optional[int] = None  # для акции «2 за 150» — количество штук

    def to_dict(self) -> dict[str, Any]:
        return {
            "value": str(self.value),
            "role": self.role,
            "raw": self.raw,
            "line": self.line,
            "label": self.label,
            "quantity": self.quantity,
        }


@dataclass
class ParsedPriceTag:
    """Результат разбора ценника до сохранения в базу."""

    barcode: Optional[str] = None
    barcode_source: str = ""                 # decoder / printed / manual
    name: Optional[str] = None
    retail_price: Optional[Decimal] = None
    second_price: Optional[Decimal] = None
    second_price_type: SecondPriceType = SecondPriceType.NONE
    second_price_condition: str = ""
    price_unit: str = "шт"
    old_price: Optional[Decimal] = None
    candidates: list[PriceCandidate] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    confidence: Optional[float] = None
    raw_text: str = ""


@dataclass(frozen=True)
class Observation:
    """Наблюдение: распознанные и/или исправленные поля одной фотографии."""

    id: int
    photo_id: int
    barcode: Optional[str]
    barcode_source: str
    name: Optional[str]
    retail_price: Optional[Decimal]
    second_price: Optional[Decimal]
    second_price_type: SecondPriceType
    second_price_condition: str
    price_unit: str
    old_price: Optional[Decimal]
    candidates: list[PriceCandidate]
    raw_text: str
    engine_name: str
    engine_version: str
    confidence: Optional[float]
    reasons: list[str]
    status: PhotoStatus
    confirmed_at: Optional[str] = None
    updated_at: str = ""


@dataclass(frozen=True)
class ImportOutcome:
    """Итог импорта папки или набора файлов."""

    accepted: list[str] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    rejected: list[tuple[str, str]] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.accepted) + len(self.duplicates) + len(self.rejected)

    def as_text(self) -> str:
        return (
            f"Принято: {len(self.accepted)} · "
            f"дубликаты: {len(self.duplicates)} · "
            f"отклонено: {len(self.rejected)}"
        )


@dataclass
class ProcessSummary:
    """Итог фоновой обработки партии."""

    total: int = 0
    processed: int = 0
    failed: int = 0
    details: list[tuple[str, str]] = field(default_factory=list)


def parse_decimal(value: Any) -> Optional[Decimal]:
    """Аккуратно приводит значение из БД/формы к Decimal или None."""
    if value is None or value == "":
        return None
    return Decimal(str(value))


def money(value: Optional[Decimal]) -> str:
    """Форматирует деньги для интерфейса: 129.90 -> «129,90»."""
    if value is None:
        return ""
    return f"{value:.2f}".replace(".", ",")
