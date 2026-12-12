"""Демонстрационные ценники по контрольным примерам из ТЗ.

Генератор рисует PNG-картинки и манифест с текстом. Манифест нужен
для демо-режима: если OCR ещё не установлен, интерфейс всё равно
показывает полный цикл «фото → поля → проверка → Excel».

Штрихкоды нарисованы настоящими полосами EAN-13, поэтому zxing-cpp
читает их так же, как фотографию с полки.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFont

from .config import DEMO_DIR, DEMO_MANIFEST

# ---------------------------------------------------------------------------
# Кодирование EAN-13 (рисуем полосы без внешних библиотек)
# ---------------------------------------------------------------------------
L_CODES = {
    "0": "0001101", "1": "0011001", "2": "0010011", "3": "0111101",
    "4": "0100011", "5": "0110001", "6": "0101111", "7": "0111011",
    "8": "0110111", "9": "0001011",
}
G_CODES = {
    "0": "0100111", "1": "0110011", "2": "0011011", "3": "0100001",
    "4": "0011101", "5": "0111001", "6": "0000101", "7": "0010001",
    "8": "0001001", "9": "0010111",
}
R_CODES = {
    "0": "1110010", "1": "1100110", "2": "1101100", "3": "1000010",
    "4": "1011100", "5": "1001110", "6": "1010000", "7": "1000100",
    "8": "1001000", "9": "1110100",
}
PARITY = {
    "0": "LLLLLL", "1": "LLGLGG", "2": "LLGGLG", "3": "LLGGGL",
    "4": "LGLLGG", "5": "LGGLLG", "6": "LGGGLL", "7": "LGLGLG",
    "8": "LGLGGL", "9": "LGGLGL",
}


def ean13_modules(code: str) -> str:
    if len(code) != 13 or not code.isdigit():
        raise ValueError(f"EAN-13 должен содержать 13 цифр: {code!r}")
    parity = PARITY[code[0]]
    bits = ["101"]
    for index, digit in enumerate(code[1:7]):
        table = L_CODES if parity[index] == "L" else G_CODES
        bits.append(table[digit])
    bits.append("01010")
    for digit in code[7:]:
        bits.append(R_CODES[digit])
    bits.append("101")
    return "".join(bits)


# ---------------------------------------------------------------------------
# Описание демо-кейсов
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class DemoSpec:
    key: str
    title: str
    purpose: str
    lines: list[str]
    barcode: Optional[str]
    expected: dict
    low_confidence: bool = False
    decoder_override: Optional[str] = None
    extra_files: list[str] = field(default_factory=list)

    @property
    def filename(self) -> str:
        return f"{self.key}.png"


DEMO_SPECS: list[DemoSpec] = [
    DemoSpec(
        key="01_regular",
        title="Обычный ценник",
        purpose="Одна цена без акции должна попасть в «Розничную».",
        barcode="4601234567893",
        lines=["Сыр «Российский» 45%", "4601234567893", "129,90"],
        expected={
            "barcode": "4601234567893",
            "name_contains": "Сыр",
            "retail": "129.90",
            "second": None,
            "second_type": "none",
            "condition": "",
            "old_price": None,
            "unit": "шт",
            "reasons_contain": [],
        },
    ),
    DemoSpec(
        key="02_two_prices",
        title="Акция с двумя ценами",
        purpose="Обычная цена и цена по карте разводятся по разным полям.",
        barcode="4601234567893",
        lines=[
            "Сок «Добрый» апельсин 1 л",
            "4601234567893",
            "Обычная цена 109,90",
            "Цена по карте 89,90",
        ],
        expected={
            "barcode": "4601234567893",
            "name_contains": "Сок",
            "retail": "109.90",
            "second": "89.90",
            "second_type": "card",
            "condition": "",
            "old_price": None,
            "unit": "шт",
            "reasons_contain": [],
        },
    ),
    DemoSpec(
        key="03_card_only",
        title="Только цена по карте",
        purpose="Цену по карте нельзя переносить в обычную.",
        barcode="4601234567893",
        lines=[
            "Кофе Jacobs Monarch 190 г",
            "4601234567893",
            "Цена по карте",
            "199,00",
        ],
        expected={
            "barcode": "4601234567893",
            "name_contains": "Кофе",
            "retail": None,
            "second": "199.00",
            "second_type": "card",
            "condition": "",
            "old_price": None,
            "unit": "шт",
            "reasons_contain": [],
        },
    ),
    DemoSpec(
        key="04_old_price",
        title="Зачёркнутая старая цена",
        purpose="Старая цена сохраняется в контексте, а не выдаётся за обычную.",
        barcode="4601234567893",
        lines=[
            "Шоколад «Алёнка» 90 г",
            "4601234567893",
            "Старая цена 159,90",
            "Акция 119,90",
        ],
        expected={
            "barcode": "4601234567893",
            "name_contains": "Шоколад",
            "retail": None,
            "second": "119.90",
            "second_type": "promo",
            "condition": "",
            "old_price": "159.90",
            "unit": "шт",
            "reasons_contain": [],
        },
    ),
    DemoSpec(
        key="05_per_kg",
        title="Цена за килограмм",
        purpose="Единица измерения сохраняется, а не превращается в вторую цену.",
        barcode="4601234567893",
        lines=["Яблоки «Гала»", "4601234567893", "Цена за кг 149,90"],
        expected={
            "barcode": "4601234567893",
            "name_contains": "Яблоки",
            "retail": "149.90",
            "second": None,
            "second_type": "none",
            "condition": "",
            "old_price": None,
            "unit": "кг",
            "reasons_contain": [],
        },
    ),
    DemoSpec(
        key="06_package_and_kg",
        title="Цена упаковки рядом с ценой за кг",
        purpose="Цена за кг не должна становиться второй ценой упаковки.",
        barcode="4601234567893",
        lines=[
            "Сыр «Гауда» 200 г",
            "4601234567893",
            "Упаковка 199,90",
            "Цена за кг 999,50",
        ],
        expected={
            "barcode": "4601234567893",
            "name_contains": "Сыр",
            "retail": "199.90",
            "second": None,
            "second_type": "none",
            "condition": "",
            "old_price": None,
            "unit": "шт",
            "reasons_contain": [],
        },
    ),
    DemoSpec(
        key="07_two_for_150",
        title="Акция «2 за 150»",
        purpose="Сохранить 150 и условие, а не выдумывать цену 75 за штуку.",
        barcode="4601234567893",
        lines=["Пельмени «Сибирские» 800 г", "4601234567893", "2 за 150"],
        expected={
            "barcode": "4601234567893",
            "name_contains": "Пельмени",
            "retail": None,
            "second": "150.00",
            "second_type": "quantity",
            "condition": "за 2 шт.",
            "old_price": None,
            "unit": "шт",
            "reasons_contain": [],
        },
    ),
    DemoSpec(
        key="08_big_kopecks",
        title="Крупные рубли и мелкие копейки",
        purpose="«1 299 руб. 50 коп.» превращается в 1299.50.",
        barcode="4601234567893",
        lines=["Телевизор LG 43\"", "4601234567893", "1 299 руб. 50 коп."],
        expected={
            "barcode": "4601234567893",
            "name_contains": "Телевизор",
            "retail": "1299.50",
            "second": None,
            "second_type": "none",
            "condition": "",
            "old_price": None,
            "unit": "шт",
            "reasons_contain": [],
        },
    ),
    DemoSpec(
        key="09_no_barcode",
        title="Отсутствует ШК",
        purpose="Без штрихкода строку нельзя подтвердить — нужна проверка.",
        barcode=None,
        lines=["Молоко «Простоквашино» 3,2%", "89,90"],
        expected={
            "barcode": None,
            "name_contains": "Молоко",
            "retail": "89.90",
            "second": None,
            "second_type": "none",
            "condition": "",
            "old_price": None,
            "unit": "шт",
            "reasons_contain": ["ШК не найден"],
        },
    ),
    DemoSpec(
        key="10_leading_zero",
        title="Ведущий ноль в ШК",
        purpose="Код 0460123456786 сохраняется текстом, ноль не теряется.",
        barcode="0460123456786",
        lines=["Батон нарезной 400 г", "0460123456786", "39,90"],
        expected={
            "barcode": "0460123456786",
            "name_contains": "Батон",
            "retail": "39.90",
            "second": None,
            "second_type": "none",
            "condition": "",
            "old_price": None,
            "unit": "шт",
            "reasons_contain": [],
        },
    ),
    DemoSpec(
        key="11_glare",
        title="Блик / низкая уверенность OCR",
        purpose="Строка подсвечивается и просит ручную проверку.",
        barcode="4601234567893",
        lines=["Масло сливочное 82,5%", "4601234567893", "189,90"],
        low_confidence=True,
        expected={
            "barcode": "4601234567893",
            "name_contains": "Масло",
            "retail": "189.90",
            "second": None,
            "second_type": "none",
            "condition": "",
            "old_price": None,
            "unit": "шт",
            "reasons_contain": ["Низкая уверенность"],
        },
    ),
    DemoSpec(
        key="12_cropped",
        title="Обрезанный ценник",
        purpose="Недостающие данные не выдумываются, строка идёт на проверку.",
        barcode=None,
        lines=["Салфетки бумажные 100 шт", "59,90"],
        expected={
            "barcode": None,
            "name_contains": "Салфетки",
            "retail": "59.90",
            "second": None,
            "second_type": "none",
            "condition": "",
            "old_price": None,
            "unit": "шт",
            "reasons_contain": ["ШК не найден"],
        },
    ),
    DemoSpec(
        key="13_multiple_tags",
        title="Несколько ценников в кадре",
        purpose="Программа не гадает, а просит выделить/проверить каждый.",
        barcode=None,
        lines=[
            "Сыр «Российский» 45%",
            "129,90",
            "Кефир «Домик в деревне» 1%",
            "79,90",
        ],
        expected={
            "barcode": None,
            "name_contains": None,
            "retail": None,
            "second": None,
            "second_type": "none",
            "condition": "",
            "old_price": None,
            "unit": "шт",
            "reasons_contain": ["Несколько чисел"],
        },
    ),
    DemoSpec(
        key="14_duplicate_barcode",
        title="Одинаковый ШК с разными ценами",
        purpose="Возможный дубль показывается, но записи не удаляются.",
        barcode="4601234567893",
        lines=["Сыр «Российский» 45%", "4601234567893", "119,90"],
        expected={
            "barcode": "4601234567893",
            "name_contains": "Сыр",
            "retail": "119.90",
            "second": None,
            "second_type": "none",
            "condition": "",
            "old_price": None,
            "unit": "шт",
            "reasons_contain": [],
        },
    ),
    DemoSpec(
        key="15_discount_percent",
        title="Скидка в процентах",
        purpose="Процент скидки не является ценой.",
        barcode="4601234567893",
        lines=[
            "Йогурт «Активиа» 150 г",
            "4601234567893",
            "Скидка 20%",
            "Цена 99,90",
        ],
        expected={
            "barcode": "4601234567893",
            "name_contains": "Йогурт",
            "retail": "99.90",
            "second": None,
            "second_type": "none",
            "condition": "",
            "old_price": None,
            "unit": "шт",
            "reasons_contain": [],
        },
    ),
    DemoSpec(
        key="16_three_for_300",
        title="Акция «3 за 300»",
        purpose="Количество и сумма сохраняются вместе.",
        barcode="4601234567893",
        lines=["Йогурт «Активиа» 150 г", "4601234567893", "3 за 300"],
        expected={
            "barcode": "4601234567893",
            "name_contains": "Йогурт",
            "retail": None,
            "second": "300.00",
            "second_type": "quantity",
            "condition": "за 3 шт.",
            "old_price": None,
            "unit": "шт",
            "reasons_contain": [],
        },
    ),
    DemoSpec(
        key="17_barcode_mismatch",
        title="ШК с полос не совпал с цифрами",
        purpose="Расхождение — повод для ручной проверки, а не для догадки.",
        barcode="4601234567893",
        decoder_override="4006381333931",
        lines=["Сыр «Российский» 45%", "4601234567893", "129,90"],
        expected={
            "barcode": "4006381333931",
            "name_contains": "Сыр",
            "retail": "129.90",
            "second": None,
            "second_type": "none",
            "condition": "",
            "old_price": None,
            "unit": "шт",
            "reasons_contain": ["не совпадают"],
        },
    ),
    DemoSpec(
        key="18_ambiguous_prices",
        title="Неясное назначение двух цен",
        purpose="Нельзя назначать обычную цену по размеру — нужна проверка.",
        barcode="4601234567893",
        lines=[
            "Кетчуп «Балтимор» 350 г",
            "4601234567893",
            "109,90",
            "Цена по карте 89,90",
        ],
        expected={
            "barcode": "4601234567893",
            "name_contains": "Кетчуп",
            "retail": None,
            "second": "89.90",
            "second_type": "card",
            "condition": "",
            "old_price": None,
            "unit": "шт",
            "reasons_contain": ["уточните"],
        },
    ),
]


# ---------------------------------------------------------------------------
# Отрисовка
# ---------------------------------------------------------------------------
def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        Path("C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else
             "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ]
    for path in candidates:
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size)
            except OSError:
                continue
    return ImageFont.load_default()


def _draw_centered(draw: ImageDraw.ImageDraw, text: str, y: int, font, fill="black") -> int:
    width = draw.textbbox((0, 0), text, font=font)[2]
    draw.text(((760 - width) / 2, y), text, font=font, fill=fill)
    return y + (draw.textbbox((0, 0), text, font=font)[3] - draw.textbbox((0, 0), text, font=font)[1]) + 18


def _draw_barcode(
    draw: ImageDraw.ImageDraw,
    code: str,
    x_center: int,
    y: int,
    printed: Optional[str] = None,
) -> int:
    bits = ean13_modules(code)
    module = 2
    width = len(bits) * module
    x = x_center - width // 2
    bar_height = 76
    for index, bit in enumerate(bits):
        if bit == "1":
            extra = 8 if index < 3 or 45 <= index <= 49 or index > len(bits) - 4 else 0
            draw.rectangle(
                [x + index * module, y, x + index * module + module - 1, y + bar_height + extra],
                fill="black",
            )
    digits_font = _font(20)
    digits = printed or code
    digit_width = draw.textbbox((0, 0), digits, font=digits_font)[2]
    draw.text((x_center - digit_width / 2, y + bar_height + 12), digits, font=digits_font, fill="black")
    return y + bar_height + 40


def draw_price_tag(spec: DemoSpec, path: Path) -> None:
    height = 170 + 44 * len(spec.lines) + (95 if spec.barcode else 0)
    image = Image.new("RGB", (760, height), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle([18, 18, 742, height - 18], outline=(210, 210, 210), width=2)

    y = 44
    for index, line in enumerate(spec.lines):
        if line == spec.barcode:
            # Для кейса «ШК с полос не совпал с цифрами» рисуем другие
            # полосы, а печатаем цифры ценника: так проверяется сверка.
            encoded = spec.decoder_override or spec.barcode
            y = _draw_barcode(draw, encoded, 380, y, printed=spec.barcode)
            continue
        font = _font(34, bold=True) if index == 0 else _font(30)
        y = _draw_centered(draw, line, y, font)
    image.save(path)


def generate_demo_images(
    folder: Path = DEMO_DIR / "images",
    manifest_path: Path = DEMO_MANIFEST,
) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    created: list[Path] = []
    manifest: dict[str, dict] = {}

    for spec in DEMO_SPECS:
        path = folder / spec.filename
        draw_price_tag(spec, path)
        created.append(path)
        manifest[spec.filename] = {
            "title": spec.title,
            "lines": spec.lines,
            "confidences": [0.35 if spec.low_confidence else 0.94] * len(spec.lines),
        }

    broken = folder / "99_corrupted.jpg"
    broken.write_bytes(b"this is not an image, just a broken demo file")
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return created


if __name__ == "__main__":  # pragma: no cover
    for created_path in generate_demo_images():
        print(created_path)
