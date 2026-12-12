"""Импорт фотографий из папки или из браузера.

Проверяет расширение, размер файла и количество пикселей, считает
контрольную сумму и не даёт повторно добавить тот же файл в партию
(раздел 4 и 8 ТЗ). Оригинал сохраняется без изменений.
"""

from __future__ import annotations

import hashlib
import re
from io import BytesIO
from pathlib import Path
from typing import Iterable, Optional

from PIL import Image, UnidentifiedImageError

from .config import (
    ALLOWED_EXTENSIONS,
    DATA_DIR,
    MAX_FILE_MB,
    MAX_PIXELS,
    ORIGINALS_DIR,
)
from .db import DatabaseManager
from .models import ImportOutcome


class FolderImporter:
    """Регистрирует фотографии в базе и складывает оригиналы в data/originals."""

    def __init__(
        self,
        db: DatabaseManager,
        originals_dir: Path = ORIGINALS_DIR,
        max_file_mb: float = MAX_FILE_MB,
        max_pixels: int = MAX_PIXELS,
    ) -> None:
        self.db = db
        self.originals_dir = Path(originals_dir)
        self.max_file_mb = max_file_mb
        self.max_pixels = max_pixels

    # ------------------------------------------------------------------
    # Публичные методы
    # ------------------------------------------------------------------
    def import_folder(
        self, batch_id: int, folder: str | Path, recursive: bool = True
    ) -> ImportOutcome:
        folder = Path(folder).expanduser()
        if not folder.is_dir():
            raise ValueError(f"Папка не найдена: {folder}")

        pattern = "**/*" if recursive else "*"
        files = sorted(
            path for path in folder.glob(pattern) if path.is_file()
        )
        outcome = ImportOutcome()
        for path in files:
            try:
                data = path.read_bytes()
            except OSError as exc:
                outcome.rejected.append((path.name, f"Не удалось прочитать файл: {exc}"))
                continue
            self._accept(batch_id, path.name, data, outcome)
        return outcome

    def import_uploads(
        self, batch_id: int, uploads: Iterable[object]
    ) -> ImportOutcome:
        """Импорт файлов из Streamlit (небольшими порциями)."""
        outcome = ImportOutcome()
        for upload in uploads:
            name = getattr(upload, "name", None)
            if name and hasattr(upload, "getvalue"):
                data = upload.getvalue()
            elif isinstance(upload, tuple) and len(upload) == 2:
                name, data = upload
            else:
                outcome.rejected.append(("неизвестный файл", "Неподдерживаемый формат передачи"))
                continue
            self._accept(batch_id, str(name), bytes(data), outcome)
        return outcome

    def import_demo_folder(self, batch_id: int, folder: Path) -> ImportOutcome:
        """То же, что import_folder, но без права менять демо-файлы."""
        return self.import_folder(batch_id, folder, recursive=False)

    # ------------------------------------------------------------------
    # Внутренняя логика
    # ------------------------------------------------------------------
    def _accept(
        self,
        batch_id: int,
        filename: str,
        data: bytes,
        outcome: ImportOutcome,
    ) -> None:
        safe_name = _safe_filename(filename)
        suffix = Path(safe_name).suffix.lower()
        if suffix not in ALLOWED_EXTENSIONS:
            outcome.rejected.append((filename, "Формат не поддерживается (нужен JPG или PNG)"))
            return

        size_mb = len(data) / (1024 * 1024)
        if size_mb > self.max_file_mb:
            outcome.rejected.append(
                (filename, f"Файл больше {self.max_file_mb:g} МБ ({size_mb:.1f} МБ)")
            )
            return

        try:
            with Image.open(BytesIO(data)) as image:
                image.verify()
            with Image.open(BytesIO(data)) as image:
                width, height = image.size
        except (UnidentifiedImageError, OSError):
            outcome.rejected.append((filename, "Файл повреждён или не является изображением"))
            return

        if width * height > self.max_pixels:
            outcome.rejected.append(
                (filename, f"Слишком большое разрешение: {width}×{height}")
            )
            return

        checksum = hashlib.sha256(data).hexdigest()
        if self.db.find_photo_by_checksum(batch_id, checksum):
            outcome.duplicates.append(filename)
            return

        target_dir = self.originals_dir / str(batch_id)
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / f"{checksum[:12]}_{safe_name}"
        try:
            target.write_bytes(data)
        except OSError as exc:
            outcome.rejected.append((filename, f"Не удалось сохранить копию: {exc}"))
            return

        stored = _relative_to_data(target)
        _, created = self.db.add_photo(
            batch_id=batch_id,
            filename=filename,
            stored_path=stored,
            checksum=checksum,
            width=width,
            height=height,
        )
        if created:
            outcome.accepted.append(filename)
        else:
            target.unlink(missing_ok=True)
            outcome.duplicates.append(filename)


def _safe_filename(filename: str) -> str:
    name = Path(filename).name
    name = re.sub(r"[^\w.\- ()\[\]]+", "_", name, flags=re.UNICODE)
    stem, suffix = Path(name).stem[:80], Path(name).suffix
    return f"{stem or 'photo'}{suffix.lower()}"


def _relative_to_data(path: Path) -> str:
    try:
        return path.resolve().relative_to(DATA_DIR).as_posix()
    except ValueError:
        return str(path.resolve())
