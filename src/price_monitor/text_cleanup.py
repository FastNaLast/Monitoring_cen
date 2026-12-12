"""Мелкая чистка текста после OCR.

Распознаватель иногда путает цифры с похожими буквами: «0» и «о»,
«3» и «з», «1» и «l», а запятую в цене читает как двоеточие.
Заменяем такие символы только в явно числовых фрагментах (рядом есть
запятая/точка или знак валюты), чтобы не испортить наименование
товара вроде «Сыр Российский 45%».
"""

from __future__ import annotations

import re

# Похожие символы: буква -> цифра.
LOOKALIKES = str.maketrans(
    {
        "о": "0",
        "О": "0",
        "o": "0",
        "O": "0",
        "з": "3",
        "З": "3",
        "б": "6",
        "Б": "6",
        "l": "1",
        "I": "1",
        "|": "1",
        "S": "5",
        "s": "5",
    }
)

LOOKALIKE_CHARS = "0-9о Оoз Зб Бl I|S s".replace(" ", "")
TOKEN_RE = re.compile(r"[0-9A-Za-zА-Яа-яЁё.,:;%№+\-]+")
# Хвост вида «1о9,9о» или «89.9O» в конце слитного блока текста.
NUMERIC_TAIL_RE = re.compile(
    rf"([{LOOKALIKE_CHARS}]{{1,8}}[.,][{LOOKALIKE_CHARS}]{{0,4}})$"
)
COLON_BETWEEN_DIGITS_RE = re.compile(r"(?<=\d)[:;](?=\d)")


def _clean_number(text: str) -> str | None:
    """Переводит «129,9о» в «129,90», если это действительно число."""
    replaced = text.translate(LOOKALIKES)
    if not re.fullmatch(r"[\d.,]+", replaced):
        return None
    if not any(ch.isdigit() for ch in replaced):
        return None
    if replaced.count(",") > 1 or replaced.count(".") > 1:
        return None
    return replaced


def _fix_token(token: str) -> str:
    # Сначала двоеточие между цифрами — это почти всегда запятая.
    token = COLON_BETWEEN_DIGITS_RE.sub(",", token)

    # Целиком числовой токен: «129,9о».
    if re.fullmatch(r"[\d.,]+|[\d.,]*[.,][\d.,]*", token):
        cleaned = _clean_number(token)
        if cleaned:
            return cleaned

    # Число приклеилось к подписи: «Обычнаяцена109,9о».
    match = NUMERIC_TAIL_RE.search(token)
    if match and any(ch.isdigit() for ch in match.group(1)):
        cleaned = _clean_number(match.group(1))
        if cleaned and re.search(r"\d[.,]\d", cleaned):
            return token[: match.start()] + cleaned
    return token


def fix_ocr_digits(text: str) -> str:
    """Заменяет буквы-двойники цифрами в числовых фрагментах.

    >>> fix_ocr_digits("129,9о")
    '129,90'
    >>> fix_ocr_digits("Сыр Российский 45%")
    'Сыр Российский 45%'
    >>> fix_ocr_digits("Цена 1о9,9о")
    'Цена 109,90'
    """
    if not text:
        return text
    return TOKEN_RE.sub(lambda match: _fix_token(match.group(0)), text)
