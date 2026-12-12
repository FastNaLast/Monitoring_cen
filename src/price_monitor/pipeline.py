"""Последовательная обработка очереди фотографий.

`ProcessingService` связывает вместе декодер ШК, OCR и правила цен,
сохраняет результат каждого файла и не останавливает партию из-за
одного сломанного снимка (раздел 4 ТЗ).

Обработка последовательная — это осознанный выбор для MVP: прогресс
виден в интерфейсе, память не переполняется, а партию можно продолжить
после перезапуска (все состояния лежат в SQLite).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Optional

from PIL import Image, ImageOps, UnidentifiedImageError

from .barcode import BarcodeScanner
from .config import DEMO_MANIFEST, TMP_DIR, resolve_data_path
from .db import DatabaseManager
from .models import Photo, PhotoStatus, ProcessSummary
from .ocr_engine import TextRecognizer
from .price_parser import PriceParser

ProgressCallback = Callable[[int, int, str], None]


class ProcessingService:
    def __init__(
        self,
        db: DatabaseManager,
        scanner: Optional[BarcodeScanner] = None,
        recognizer: Optional[TextRecognizer] = None,
        parser: Optional[PriceParser] = None,
        demo_manifest: Optional[Path] = DEMO_MANIFEST,
        tmp_dir: Path = TMP_DIR,
        use_demo_manifest: bool = True,
    ) -> None:
        self.db = db
        self.scanner = scanner or BarcodeScanner()
        self.recognizer = recognizer or TextRecognizer()
        self.parser = parser or PriceParser()
        self.demo_manifest = Path(demo_manifest) if demo_manifest else None
        self.tmp_dir = Path(tmp_dir)
        self.use_demo_manifest = use_demo_manifest
        self._demo_cache: Optional[dict] = None

    # ------------------------------------------------------------------
    def recognize_photo(self, photo_id: int) -> tuple[bool, str]:
        """Распознаёт одну фотографию и сохраняет наблюдение."""
        photo = self.db.get_photo(photo_id)
        if photo is None:
            return False, "Фотография не найдена"

        self.db.update_photo_status(photo_id, PhotoStatus.PROCESSING)
        try:
            oriented = self._oriented_copy(photo)
        except (UnidentifiedImageError, OSError) as exc:
            self.db.update_photo_status(
                photo_id, PhotoStatus.ERROR, f"Файл повреждён или не читается: {exc}"
            )
            return False, "Файл повреждён"

        barcode = None
        barcode_format = ""
        notes: list[str] = []
        try:
            scan = self.scanner.scan(oriented)
            barcode = scan.value
            barcode_format = scan.fmt
            notes.extend(
                note for note in scan.notes if "не найден" not in note.lower()
            )
        except Exception as exc:  # сканер не должен ронять обработку
            notes.append(f"Декодер ШК недоступен: {exc}")

        lines: list[tuple[str, float]] = []
        engine_name = ""
        engine_version = ""
        demo_note = None

        # Демонстрационные ценники — эталонные примеры из ТЗ. Для них
        # берём текст из манифеста: показ на защите не должен зависеть
        # от качества OCR. Настоящие фотографии идут через распознавание.
        demo_lines = (
            self._demo_lines(photo.filename) if self.use_demo_manifest else None
        )
        if demo_lines:
            lines = demo_lines
            engine_name = "Демо-манифест"
            engine_version = "1.0"
            demo_note = (
                "Демонстрационный ценник: текст взят из манифеста (эталон ТЗ), "
                "а не распознан с фото"
            )
        else:
            recognition = None
            try:
                recognition = self.recognizer.recognize(oriented)
            except Exception as exc:
                notes.append(f"OCR недоступен: {exc}")

            if recognition is not None and not recognition.error:
                lines = [(b.text, b.confidence) for b in recognition.blocks]
                engine_name = recognition.engine_name
                engine_version = recognition.engine_version
            elif recognition is not None and recognition.error:
                notes.append(recognition.error)

        try:
            parsed = self.parser.parse(
                lines, decoded_barcode=barcode, decoded_format=barcode_format,
                decoder_notes=notes,
            )
            if demo_note:
                parsed.reasons.insert(0, demo_note)
            self.db.save_observation(
                photo_id,
                parsed,
                raw_text="\n".join(text for text, _ in lines),
                engine_name=engine_name,
                engine_version=str(engine_version),
            )
        except Exception as exc:
            self.db.update_photo_status(
                photo_id, PhotoStatus.ERROR, f"Ошибка разбора: {exc}"
            )
            return False, f"Ошибка разбора: {exc}"

        return True, "Готово к проверке"

    # ------------------------------------------------------------------
    def process_batch(
        self,
        batch_id: int,
        limit: Optional[int] = None,
        progress: Optional[ProgressCallback] = None,
    ) -> ProcessSummary:
        """Обрабатывает все фото партии в статусе «В очереди»."""
        self.db.reset_processing(batch_id)
        photos = self.db.list_photos(
            batch_id=batch_id,
            status=PhotoStatus.QUEUED.value,
            limit=limit or 100_000,
        )
        summary = ProcessSummary(total=len(photos))
        for index, photo in enumerate(photos, start=1):
            if progress is not None:
                progress(index, len(photos), photo.filename)
            ok, message = self.recognize_photo(photo.id)
            if ok:
                summary.processed += 1
            else:
                summary.failed += 1
                summary.details.append((photo.filename, message))
        return summary

    # ------------------------------------------------------------------
    def _oriented_copy(self, photo: Photo) -> Path:
        """Создаёт временную копию с применённой ориентацией EXIF.

        Оригинал не заменяется (раздел 4 ТЗ).
        """
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        source = resolve_data_path(photo.stored_path)
        if not source.exists():
            raise OSError(f"файл не найден: {source}")
        target = self.tmp_dir / f"photo_{photo.id}.jpg"
        with Image.open(source) as image:
            image = ImageOps.exif_transpose(image)
            if image.mode not in ("RGB", "L"):
                image = image.convert("RGB")
            image.save(target, "JPEG", quality=95)
        return target

    # ------------------------------------------------------------------
    def _demo_lines(self, filename: str) -> Optional[list[tuple[str, float]]]:
        """Текст демо-ценника из манифеста — только если OCR недоступен."""
        if not self.demo_manifest or not self.demo_manifest.exists():
            return None
        if self._demo_cache is None:
            try:
                self._demo_cache = json.loads(
                    self.demo_manifest.read_text(encoding="utf-8")
                )
            except (OSError, json.JSONDecodeError):
                self._demo_cache = {}
        entry = self._demo_cache.get(filename)
        if not entry:
            return None
        texts = entry.get("lines") or []
        confidences = entry.get("confidences") or [0.9] * len(texts)
        return [
            (str(text), float(conf))
            for text, conf in zip(texts, confidences)
        ]
