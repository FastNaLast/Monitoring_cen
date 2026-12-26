"""Чистые правила разбора ценников — ТВОЯ ЧАСТЬ ПРОЕКТА.

Здесь нет Streamlit, SQLite и OCR: только функции, которые принимают
строку и возвращают результат. Поэтому их легко проверить тестами
и легко объяснить.

Как работать:
1. Читай докстринг каждой функции — там контракт и примеры.
2. Пиши код в теле функции вместо `raise NotImplementedError`.
3. Запускай тесты:
       .venv\\Scripts\\python.exe -m pytest tests\\test_price_rules.py -v
4. Доводи до 63 passed. Тесты менять нельзя — они и есть ТЗ.
5. Если застрял — спроси подсказку, но не проси готовый код.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

# Подсказка: удобные символы, которые встречаются в ценниках.
NBSP = "\u00a0"   # неразрывный пробел
NNBSP = "\u202f"  # узкий неразрывный пробел

def normalize_barcode(raw: str) -> str | None:
    """Очищает штрихкод, сохраняя ведущие нули.

    Допускаются только цифры, пробелы и дефисы.
    Длина результата: 8, 12, 13 или 14 цифр.
    """
    if not raw:
        return None

    for ch in raw:
        if not (ch.isdigit() or ch == " " or ch == "-"):
            return None

    digits = ""
    for ch in raw:
        if ch.isdigit():
            digits += ch

    if len(digits) not in (8, 12, 13, 14):
        return None

    return digits

def gtin_check_digit(body: str) -> int:
    """Считает контрольную цифру для EAN-8/13, UPC-A (12) и GTIN-14.

    `body` — все цифры КРОМЕ последней (контрольной).
    Алгоритм (стандарт GS1):
    - идём по цифрам справа налево;
    - веса чередуются: 3, 1, 3, 1, ... (крайняя правая цифра тела — вес 3);
    - сумма = Σ цифра × вес;
    - контрольная цифра = (10 - сумма % 10) % 10.
    """
    # 1. Тело должно состоять только из цифр
    if not body.isdigit():
        raise ValueError("body должен состоять только из цифр")

    # 2. Сумма цифр с весами
    total = 0
    for i, ch in enumerate(reversed(body)):
        weight = 3 if i % 2 == 0 else 1
        total += int(ch) * weight

    # 3. Контрольная цифра
    return (10 - total % 10) % 10


def is_valid_barcode(code: str) -> bool:
    """Проверяет длину, символы и контрольную цифру штрихкода.

    Правила:
    - код должен состоять только из цифр;
    - длина 8, 12, 13 или 14;
    - последняя цифра равна `gtin_check_digit(code[:-1])`.

    Примеры:
        is_valid_barcode("4601234567893") -> True
        is_valid_barcode("4601234567890") -> False  (неверная контрольная)
        is_valid_barcode("46012340")      -> True   (EAN-8)
        is_valid_barcode("036000291452")  -> True   (UPC-A)
        is_valid_barcode("12345678")      -> True
        is_valid_barcode("460123456789a") -> False
        is_valid_barcode("")              -> False
    """
    # 1. Только цифры; пустая строка тоже даёт False
    if not code.isdigit():
        return False

    # 2. Допустимые длины
    if len(code) not in (8, 12, 13, 14):
        return False

    # 3. Последняя цифра должна совпасть с контрольной
    return int(code[-1]) == gtin_check_digit(code[:-1])


def normalize_money(raw: str) -> Decimal | None:
    """Превращает текст с ценой в Decimal с двумя знаками после запятой.

    Что нужно поддержать:
    - запятая и точка как разделитель: "129,90" и "129.90";
    - пробелы (обычные, неразрывные) как разделитель тысяч: "1 299,90";
    - необязательный знак валюты: "129,90 ₽", "129.90 руб.";
    - отдельно напечатанные копейки: "1 299 руб. 50 коп." -> 1299.50;
    - целые цены: "129" -> Decimal("129.00");
    - три знака после запятой, буквы, отрицательные значения -> None.

    Возвращай Decimal, округлённый/дополненный до 2 знаков:
        Decimal("129.9").quantize(Decimal("0.01")) -> Decimal("129.90")

    Примеры:
        normalize_money("129,90")            -> Decimal("129.90")
        normalize_money("1 299,90")          -> Decimal("1299.90")
        normalize_money("1 299 руб. 50 коп.")-> Decimal("1299.50")
        normalize_money("129")               -> Decimal("129.00")
        normalize_money("12,345")            -> None
        normalize_money("бесплатно")         -> None
        normalize_money("-5")                -> None

    Подсказка: сначала замени NBSP/NNBSP на обычный пробел и `strip()`.
    Затем отдельно обработай шаблон «... руб ... коп.», а потом общий шаблон.
    Учти: "0" — допустимая цена (0.00), а вот парсер сам решит, что это ошибка.
    """
    if not isinstance(raw, str):
        return None

    # 1. Приводим пробелы к обычному виду и убираем лишние по краям.
    text = raw.replace(NBSP, " ").replace(NNBSP, " ")
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return None

    # 2. Отдельный шаблон: «1 299 руб. 50 коп.».
    rub_kop = re.fullmatch(
        r"(?P<whole>\d{1,3}(?: \d{3})+|\d+)\s*"
        r"(?:рублей|руб\.?|р\.?)\s*"
        r"(?P<kop>\d{1,2})\s*коп\.?",
        text,
        flags=re.IGNORECASE,
    )
    if rub_kop:
        whole = rub_kop.group("whole").replace(" ", "")
        kop = rub_kop.group("kop")
        return Decimal(f"{whole}.{kop}").quantize(Decimal("0.01"))

    # 3. Общий шаблон: число с тысячными пробелами, дробной частью и валютой.
    general = re.fullmatch(
        r"(?P<whole>\d{1,3}(?: \d{3})+|\d+)"
        r"(?:[.,](?P<frac>\d{1,2}))?"
        r"\s*(?:₽|рублей|руб\.?|р\.?)?",
        text,
        flags=re.IGNORECASE,
    )
    if not general:
        return None

    whole = general.group("whole").replace(" ", "")
    frac = general.group("frac")
    try:
        value = Decimal(f"{whole}.{frac}" if frac else whole)
    except InvalidOperation:
        return None
    return value.quantize(Decimal("0.01"))


def detect_price_label(line: str) -> str:
    """Определяет назначение строки по подписям на ценнике.

    Возвращает одно из:
        "old"      — старая/зачёркнутая цена ("старая цена", "было");
        "card"     — цена по карте ("по карте", "карта", "клубная");
        "promo"    — акция ("акция", "спецпредложение", "выгодно");
        "kg"       — цена за единицу веса ("за кг", "1 кг", "/кг");
        "retail"   — обычная цена ("обычная", "розничная", "без карты", "цена");
        "discount" — скидка ("скидка");
        ""         — подписи нет.

    ВАЖЕН ПОРЯДОК: более конкретные подписи проверяй раньше общих.
    Например, "Цена по карте" — это card, а не retail.
    "Старая цена" — old, а не retail.
    Регистр не важен ("КАРТЕ" == "карте").

    Примеры:
        detect_price_label("Цена по карте")   -> "card"
        detect_price_label("Старая цена")     -> "old"
        detect_price_label("Акция")           -> "promo"
        detect_price_label("Цена за кг")      -> "kg"
        detect_price_label("Обычная цена")    -> "retail"
        detect_price_label("Скидка 20%")      -> "discount"
        detect_price_label("Сыр Российский 45%") -> ""  (процент — не скидка!)
        detect_price_label("Сыр Российский")  -> ""
        detect_price_label("ШК 4601234567893")-> ""

    Подсказка: приведи строку к нижнему регистру и ищи подстроки.
    Порядок проверок: old -> card -> promo -> kg -> retail -> discount.
    """
    text = (line or "").lower()

    # Порядок важен: конкретные подписи проверяем раньше общих.
    if any(word in text for word in ("старая", "старое", "зачёрк", "зачерк", "было")):
        return "old"

    if any(word in text for word in ("по карте", "карта", "карту", "картой", "клубная")):
        return "card"

    if any(word in text for word in ("акци", "спецпредложение", "выгодно")):
        return "promo"

    if re.search(r"(?<!\w)кг(?!\w)", text):
        return "kg"

    if any(word in text for word in ("обычная", "розничная", "без карты", "цена")):
        return "retail"

    # «%» само по себе — не скидка: «Сыр 45%» это название, а не акция.
    if "скидк" in text:
        return "discount"

    return ""



def parse_quantity_deal(line: str) -> tuple[int, Decimal] | None:
    text = (line or "").strip()
    if not text:
        return None

    # Порядок 1: «2 за 150», «3 шт. за 300,50»
    m = re.fullmatch(
        r"(?P<qty>\d+)\s*(?:шт\.?|штук[а-я]*)?\s*за\s*(?P<price>.+)",
        text,
        flags=re.IGNORECASE,
    )
    if m:
        price = normalize_money(m.group("price"))
        if price is not None:
            return (int(m.group("qty")), price)

    # Порядок 2: «150 за 2 шт»
    m = re.fullmatch(
        r"(?P<price>.+?)\s*за\s*(?P<qty>\d+)\s*(?:шт\.?|штук[а-я]*)",
        text,
        flags=re.IGNORECASE,
    )
    if m:
        price = normalize_money(m.group("price"))
        if price is not None:
            return (int(m.group("qty")), price)

    return None