"""Мониторинг цен конкурентов — учебный проект на Python.

Локальное веб-приложение: фотографии ценников → проверка → Excel.
"""

from .config import DATA_DIR, PROJECT_ROOT
from .db import DatabaseManager
from .export import ExcelReportBuilder
from .price_parser import PriceParser

__version__ = "1.0.0"

__all__ = [
    "DatabaseManager",
    "ExcelReportBuilder",
    "PriceParser",
    "DATA_DIR",
    "PROJECT_ROOT",
    "__version__",
]
