"""Чтение полос штрихкода через zxing-cpp.

Класс `BarcodeScanner` не занимается текстом и ценами: его задача —
найти полосы EAN/UPC и вернуть значение. Проверка контрольной цифры
делегирована функциям из `price_rules` (твоя часть проекта).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageOps

from .price_rules import is_valid_barcode, normalize_barcode


@dataclass
class BarcodeScan:
    value: Optional[str] = None
    fmt: str = ""
    checksum_ok: bool = False
    notes: list[str] = field(default_factory=list)
    raw_value: Optional[str] = None


def _zxing_module():
    try:  # pragma: no cover - зависит от окружения
        import zxingcpp  # type: ignore

        return zxingcpp
    except Exception:  # pragma: no cover
        return None


class BarcodeScanner:
    """Обёртка над zxing-cpp с понятным поведением, если пакета нет."""

    def __init__(self) -> None:
        self._zxing = _zxing_module()
        self._error: Optional[str] = None
        if self._zxing is None:
            self._error = (
                "Пакет zxing-cpp не установлен. Полосы ШК не читаются; "
                "введите код вручную."
            )

    @property
    def available(self) -> bool:
        return self._zxing is not None

    @property
    def version(self) -> str:
        if self._zxing is None:
            return "не установлен"
        try:
            from importlib.metadata import version

            return version("zxing-cpp")
        except Exception:  # pragma: no cover
            return "неизвестно"

    def scan(self, image_path: str | Path) -> BarcodeScan:
        """Ищет штрихкод на изображении.

        Ориентация из EXIF применяется только к копии в памяти —
        исходный файл не изменяется (раздел 4 ТЗ).
        """
        if self._zxing is None:
            return BarcodeScan(notes=[self._error or "zxing-cpp недоступен"])

        try:
            with Image.open(image_path) as image:
                image = ImageOps.exif_transpose(image).convert("RGB")
                array = np.asarray(image)
            results = self._zxing.read_barcodes(array)
        except Exception as exc:  # pragma: no cover - повреждённый файл
            return BarcodeScan(notes=[f"Не удалось прочитать изображение: {exc}"])

        if not results:
            return BarcodeScan(notes=["Штрихкод на фото не найден"])

        ordered = sorted(
            results,
            key=lambda r: 0 if _is_retail_format(r) else 1,
        )
        chosen = ordered[0]
        raw_text = getattr(chosen, "text", None) or ""
        code = normalize_barcode(raw_text) or raw_text.strip() or None
        ok = bool(code and is_valid_barcode(code))
        notes: list[str] = []
        if not ok:
            notes.append(
                "Считанный ШК не прошёл проверку контрольной цифры — "
                "сверьте с цифрами на ценнике."
            )
        return BarcodeScan(
            value=code,
            fmt=_format_name(chosen),
            checksum_ok=ok,
            notes=notes,
            raw_value=raw_text or None,
        )


def _format_name(result) -> str:  # pragma: no cover - зависит от версии zxing
    fmt = getattr(result, "format", "")
    name = getattr(fmt, "name", None)
    return str(name or fmt)


def _is_retail_format(result) -> bool:  # pragma: no cover
    name = _format_name(result).upper().replace("-", "")
    return any(token in name for token in ("EAN13", "EAN8", "UPCA", "UPCE"))
