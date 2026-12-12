"""Настройки проекта и общие пути.

Все настройки читаются из переменных окружения (см. .env.example),
поэтому пути к данным можно вынести на другой диск без правки кода.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Корень репозитория: <project>/src/price_monitor/config.py -> parents[2]
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _load_dotenv(path: Path) -> None:
    """Читает простой .env без внешних зависимостей.

    Формат: ``KEY=VALUE``, строки с ``#`` игнорируются. Уже заданные
    переменные окружения имеют приоритет.
    """
    if not path.exists():
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


_load_dotenv(PROJECT_ROOT / ".env")

DATA_DIR = Path(
    os.environ.get("PRICE_MONITOR_DATA_DIR", PROJECT_ROOT / "data")
).expanduser().resolve()

DB_PATH = Path(
    os.environ.get("PRICE_MONITOR_DB", DATA_DIR / "price_monitor.db")
).expanduser().resolve()

ORIGINALS_DIR = DATA_DIR / "originals"      # копии исходных фотографий
TMP_DIR = DATA_DIR / "tmp"                  # временные повёрнутые копии
EXPORTS_DIR = DATA_DIR / "exports"          # готовые Excel-файлы
DEMO_DIR = DATA_DIR / "demo"                # демонстрационные ценники
DEMO_MANIFEST = DEMO_DIR / "manifest.json"  # текст для демо-режима без OCR

# Модели OCR: скачиваются один раз скриптом scripts/download_ocr_model.py.
MODELS_DIR = DATA_DIR / "models"
CYRILLIC_MODEL = MODELS_DIR / "cyrillic_PP-OCRv3_rec_mobile.onnx"
CYRILLIC_KEYS = MODELS_DIR / "cyrillic_dict.txt"

# Ограничения приложения (не ограничения OCR), раздел 8 ТЗ.
MAX_FILE_MB = float(os.environ.get("PRICE_MONITOR_MAX_FILE_MB", "20"))
MAX_PIXELS = int(float(os.environ.get("PRICE_MONITOR_MAX_PIXELS", "40000000")))

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png"}

# Время интерфейса и отчётов — Екатеринбург, UTC+5 (раздел 3 ТЗ).
EKAT_TZ = timezone(timedelta(hours=5), name="UTC+5")


def ensure_dirs() -> None:
    """Создаёт рабочие папки при первом запуске."""
    for folder in (DATA_DIR, ORIGINALS_DIR, TMP_DIR, EXPORTS_DIR, DEMO_DIR, MODELS_DIR):
        folder.mkdir(parents=True, exist_ok=True)


def now_local() -> datetime:
    """Текущее время в часовом поясе отчётов."""
    return datetime.now(tz=EKAT_TZ)


def now_iso() -> str:
    """Текущее время строкой для SQLite."""
    return now_local().isoformat(timespec="seconds")


def resolve_data_path(stored: str | Path) -> Path:
    """Превращает путь из базы в абсолютный.

    В базе пути хранятся относительно папки data, поэтому проект можно
    перенести целиком на другой диск, не теряя связи с фотографиями.
    """
    path = Path(stored)
    return path if path.is_absolute() else (DATA_DIR / path)
