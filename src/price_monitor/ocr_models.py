"""Скачивание кириллической модели OCR.

Базовая модель RapidOCR распознаёт латиницу и цифры, но не кириллицу.
Для русских ценников нужна отдельная модель распознавания (около 9 МБ).
Скачивается один раз в `data/models/`; после этого `TextRecognizer`
подключает её автоматически.

Модель и словарь распространяются по лицензии Apache-2.0 в составе
проекта RapidOCR (см. docs/THIRD_PARTY_LICENSES.md).
"""

from __future__ import annotations

import hashlib
import urllib.request
from pathlib import Path
from typing import Callable, Optional

from .config import CYRILLIC_KEYS, CYRILLIC_MODEL, MODELS_DIR

MODEL_URL = (
    "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/"
    "onnx/PP-OCRv4/rec/cyrillic_PP-OCRv3_rec_mobile.onnx"
)
KEYS_URL = (
    "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/"
    "paddle/PP-OCRv4/rec/cyrillic_PP-OCRv3_rec_mobile/cyrillic_dict.txt"
)
MODEL_SHA256 = "1efb65bdc460af1c0e8733d005b20952b17ca5aac10ddb56c968333791c5eaa3"

ProgressCallback = Optional[Callable[[int, int], None]]


def model_ready() -> bool:
    """Проверяет, что модель и словарь уже лежат на диске."""
    return CYRILLIC_MODEL.exists() and CYRILLIC_KEYS.exists()


def _download(url: str, target: Path, progress: ProgressCallback = None) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "price-monitor/1.0"})
    with urllib.request.urlopen(request, timeout=120) as response:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        with tmp.open("wb") as handle:
            while True:
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                handle.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    tmp.replace(target)


def download_cyrillic_model(progress: ProgressCallback = None) -> Path:
    """Скачивает модель и словарь, проверяет контрольную сумму.

    Возвращает путь к файлу модели. Бросает RuntimeError, если скачался
    повреждённый файл.
    """
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    _download(MODEL_URL, CYRILLIC_MODEL, progress)
    _download(KEYS_URL, CYRILLIC_KEYS)

    digest = hashlib.sha256(CYRILLIC_MODEL.read_bytes()).hexdigest()
    if digest != MODEL_SHA256:
        CYRILLIC_MODEL.unlink(missing_ok=True)
        raise RuntimeError(
            "Модель скачалась повреждённой (не совпала контрольная сумма). "
            "Проверьте интернет и попробуйте ещё раз."
        )
    if CYRILLIC_KEYS.stat().st_size < 100:
        raise RuntimeError("Файл словаря пустой — попробуйте скачать ещё раз.")
    return CYRILLIC_MODEL
