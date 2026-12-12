"""Тесты импорта: дубликаты, битые файлы, лимиты, пути хранения."""

from __future__ import annotations

import shutil
from pathlib import Path

from PIL import Image

from price_monitor.importer import FolderImporter


def test_import_folder_dedup_and_reject(db, tmp_path, make_image) -> None:
    batch_id = db.create_batch("Пятёрочка", "Ленина, 10", "2026-12-12")
    first = make_image("a.jpg")
    duplicate = first.parent / "b.jpg"
    shutil.copyfile(first, duplicate)
    corrupted = first.parent / "broken.jpg"
    corrupted.write_bytes(b"this is not an image")
    gif = first.parent / "anim.gif"
    Image.new("RGB", (30, 30)).save(gif)

    importer = FolderImporter(db, originals_dir=tmp_path / "originals")
    outcome = importer.import_folder(batch_id, first.parent)

    assert outcome.accepted == ["a.jpg"]
    assert outcome.duplicates == ["b.jpg"]
    rejected_names = {name for name, _ in outcome.rejected}
    assert rejected_names == {"broken.jpg", "anim.gif"}
    assert db.count_photos(batch_id) == 1

    photo = db.list_photos(batch_id)[0]
    stored = Path(photo.stored_path)
    if not stored.is_absolute():
        stored = tmp_path / stored
    assert stored.exists()
    assert photo.width == 240 and photo.height == 120


def test_import_uploads(db, tmp_path, make_image) -> None:
    batch_id = db.create_batch("Магнит", "Мира, 5", "2026-12-12")
    image = make_image("upload.jpg")
    importer = FolderImporter(db, originals_dir=tmp_path / "originals")
    outcome = importer.import_uploads(
        batch_id,
        [
            ("phone_1.jpg", image.read_bytes()),
            ("phone_2.jpg", image.read_bytes()),
            ("bad.txt", b"no"),
        ],
    )
    assert outcome.accepted == ["phone_1.jpg"]
    assert outcome.duplicates == ["phone_2.jpg"]
    assert outcome.rejected[0][0] == "bad.txt"


def test_file_size_limit(db, tmp_path, make_image) -> None:
    batch_id = db.create_batch("Лента", "Советская, 1", "2026-12-12")
    image = make_image("big.jpg")
    importer = FolderImporter(
        db, originals_dir=tmp_path / "originals", max_file_mb=0.000001
    )
    outcome = importer.import_folder(batch_id, image.parent)
    assert outcome.accepted == []
    assert "больше" in outcome.rejected[0][1]


def test_pixel_limit(db, tmp_path, make_image) -> None:
    batch_id = db.create_batch("Дикси", "Гагарина, 3", "2026-12-12")
    image = make_image("wide.jpg", size=(400, 400))
    importer = FolderImporter(
        db, originals_dir=tmp_path / "originals", max_pixels=1000
    )
    outcome = importer.import_folder(batch_id, image.parent)
    assert outcome.accepted == []
    assert "разрешение" in outcome.rejected[0][1].lower()


def test_import_missing_folder_raises(db, tmp_path) -> None:
    batch_id = db.create_batch("Пятёрочка", "Ленина, 10", "2026-12-12")
    importer = FolderImporter(db, originals_dir=tmp_path / "originals")
    try:
        importer.import_folder(batch_id, tmp_path / "no_such_folder")
    except ValueError as exc:
        assert "не найдена" in str(exc)
    else:
        raise AssertionError("Ожидалась ошибка о ненайденной папке")
