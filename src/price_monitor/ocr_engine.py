"""Локальное распознавание текста (OCR).

Основной движок — RapidOCR (ONNX Runtime, Apache-2.0), модель с
кириллицей. Дополнительно поддерживается EasyOCR для сравнения
качества, как рекомендовано в разделе 7 ТЗ. Модель загружается один раз
и переиспользуется (раздел 8 ТЗ).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional


@dataclass
class TextBlock:
    text: str
    confidence: float = 0.0
    box: Any = None

    @property
    def top(self) -> float:
        return _box_top(self.box)

    @property
    def left(self) -> float:
        return _box_left(self.box)


@dataclass
class RecognitionResult:
    blocks: list[TextBlock] = field(default_factory=list)
    engine_name: str = ""
    engine_version: str = ""
    error: Optional[str] = None

    @property
    def lines(self) -> list[str]:
        return [b.text for b in self.blocks]

    @property
    def confidences(self) -> list[float]:
        return [b.confidence for b in self.blocks]


def _box_top(box: Any) -> float:
    try:
        return min(float(point[1]) for point in box)
    except Exception:
        return 0.0


def _box_left(box: Any) -> float:
    try:
        return min(float(point[0]) for point in box)
    except Exception:
        return 0.0


def _sort_blocks(blocks: list[TextBlock]) -> list[TextBlock]:
    """Сортирует блоки сверху вниз, внутри строки — слева направо."""
    if not blocks:
        return blocks
    ordered = sorted(blocks, key=lambda b: (b.top, b.left))
    rows: list[list[TextBlock]] = []
    for block in ordered:
        if rows and abs(block.top - rows[-1][0].top) <= 18:
            rows[-1].append(block)
        else:
            rows.append([block])
    result: list[TextBlock] = []
    for row in rows:
        result.extend(sorted(row, key=lambda b: b.left))
    return result


class TextRecognizer:
    """Ленивая обёртка над RapidOCR/EasyOCR.

    `engine="rapidocr"` — основной вариант; `engine="easyocr"` —
    альтернатива для сравнения. Если пакет не установлен, объект
    создаётся, но `available` возвращает False, а `recognize` —
    понятную ошибку вместо падения.
    """

    def __init__(self, engine: str = "rapidocr") -> None:
        self.engine = engine.lower()
        self._impl = None
        self._error: Optional[str] = None
        self._version = ""
        self._model_note = ""

    @property
    def model_note(self) -> str:
        """Какая модель распознавания подключена (для экрана настроек)."""
        self._preload()
        return self._model_note

    @property
    def available(self) -> bool:
        self._preload()
        return self._impl is not None

    @property
    def name(self) -> str:
        return "RapidOCR" if self.engine == "rapidocr" else "EasyOCR"

    @property
    def version(self) -> str:
        self._preload()
        return self._version

    @property
    def error(self) -> Optional[str]:
        self._preload()
        return self._error

    def _preload(self) -> None:
        if self._impl is not None or self._error:
            return
        if self.engine == "easyocr":
            self._load_easyocr()
        else:
            self._load_rapidocr()

    def _load_rapidocr(self) -> None:  # pragma: no cover - тяжёлые модели
        # Если пользователь скачал кириллическую модель, подключаем её:
        # базовая модель RapidOCR понимает только латиницу и цифры.
        kwargs: dict[str, Any] = {}
        try:
            from .config import CYRILLIC_KEYS, CYRILLIC_MODEL

            if CYRILLIC_MODEL.exists():
                kwargs["rec_model_path"] = str(CYRILLIC_MODEL)
                if CYRILLIC_KEYS.exists():
                    kwargs["rec_keys_path"] = str(CYRILLIC_KEYS)
                self._model_note = "кириллица (cyrillic_PP-OCRv3)"
            else:
                self._model_note = "базовая, без кириллицы"
        except Exception:  # pragma: no cover
            self._model_note = "базовая, без кириллицы"

        try:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore

            self._impl = ("rapidocr_old", RapidOCR(**kwargs))
            self._version = _package_version("rapidocr-onnxruntime")
            return
        except Exception:
            pass
        try:
            from rapidocr import RapidOCR  # type: ignore

            # Новый пакет принимает те же параметры через keyword-аргументы.
            self._impl = ("rapidocr_new", RapidOCR(rec_model_path=kwargs.get("rec_model_path")))
            self._version = _package_version("rapidocr")
            return
        except Exception as exc:
            self._error = (
                "RapidOCR не установлен или не загрузился. "
                "Установите rapidocr-onnxruntime (см. requirements.txt). "
                f"Детали: {exc}"
            )

    def _load_easyocr(self) -> None:  # pragma: no cover - тяжёлые модели
        try:
            import easyocr  # type: ignore

            self._impl = ("easyocr", easyocr, easyocr.Reader(["ru", "en"], gpu=False))
            self._version = _package_version("easyocr")
        except Exception as exc:
            self._error = f"EasyOCR не установлен или не загрузился: {exc}"

    def recognize(self, image_path: str | Path) -> RecognitionResult:
        """Распознаёт текст и возвращает блоки в порядке чтения."""
        self._preload()
        if self._impl is None:
            return RecognitionResult(
                engine_name=self.name, engine_version=self._version, error=self._error
            )

        kind, impl = self._impl[0], self._impl[1]
        try:
            if kind == "rapidocr_old":
                blocks = self._run_rapidocr_old(impl, image_path)
            elif kind == "rapidocr_new":
                blocks = self._run_rapidocr_new(impl, image_path)
            else:
                blocks = self._run_easyocr(self._impl[2], image_path)
        except Exception as exc:  # pragma: no cover
            return RecognitionResult(
                engine_name=self.name,
                engine_version=self._version,
                error=f"Ошибка OCR: {exc}",
            )
        return RecognitionResult(
            blocks=_sort_blocks(blocks),
            engine_name=self.name,
            engine_version=self._version,
        )

    @staticmethod
    def _run_rapidocr_old(engine, image_path: str | Path) -> list[TextBlock]:  # pragma: no cover
        result, _ = engine(str(image_path))
        blocks: list[TextBlock] = []
        for item in result or []:
            # item = [box, text, score]
            if len(item) < 3:
                continue
            blocks.append(
                TextBlock(text=str(item[1]), confidence=float(item[2]), box=item[0])
            )
        return blocks

    @staticmethod
    def _run_rapidocr_new(engine, image_path: str | Path) -> list[TextBlock]:  # pragma: no cover
        result = engine(str(image_path))
        texts = getattr(result, "txts", None)
        if texts is None:
            return []
        scores = getattr(result, "scores", [0.0] * len(texts))
        boxes = getattr(result, "boxes", [None] * len(texts))
        return [
            TextBlock(text=str(text), confidence=float(score or 0.0), box=box)
            for text, score, box in zip(texts, scores, boxes)
        ]

    @staticmethod
    def _run_easyocr(reader, image_path: str | Path) -> list[TextBlock]:  # pragma: no cover
        result = reader.readtext(str(image_path))
        return [
            TextBlock(text=str(item[1]), confidence=float(item[2]), box=item[0])
            for item in result or []
        ]


def _package_version(name: str) -> str:
    try:
        from importlib.metadata import version

        return version(name)
    except Exception:  # pragma: no cover
        return "неизвестно"
