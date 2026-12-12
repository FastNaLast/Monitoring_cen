"""Скачивает кириллическую модель OCR в data/models/.

Запуск из корня проекта:
    .venv\\Scripts\\python.exe scripts\\download_ocr_model.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from price_monitor.ocr_models import download_cyrillic_model, model_ready  # noqa: E402


def main() -> int:
    if model_ready():
        print("Модель уже скачана: data/models/cyrillic_PP-OCRv3_rec_mobile.onnx")
        return 0

    printed = {"pct": -1}

    def progress(done: int, total: int) -> None:
        if total:
            pct = int(done * 100 / total)
            if pct != printed["pct"] and pct % 5 == 0:
                printed["pct"] = pct
                print(f"  скачано {pct}% ({done // 1024} КБ из {total // 1024} КБ)")

    print("Скачиваю кириллическую модель RapidOCR (~9 МБ)...")
    try:
        path = download_cyrillic_model(progress)
    except Exception as exc:
        print(f"Ошибка: {exc}")
        return 1
    print(f"Готово: {path}")
    print("Модель подключится при следующем запуске приложения.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
