"""Правила разбора текста ценника на четыре поля.

`PriceParser` получает строки OCR (и, если повезло, штрихкод от
декодера) и пытается понять:
  * где наименование;
  * какая цена обычная, какая — специальная;
  * что за условие акции («2 за 150», «по карте»);
  * можно ли доверять штрихкоду.

Главный принцип ТЗ: лучше оставить поле пустым и попросить человека
проверить, чем уверенно записать неверную цену.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Optional, Sequence

from .models import ParsedPriceTag, PriceCandidate, SecondPriceType
from .price_rules import (
    detect_price_label,
    is_valid_barcode,
    normalize_barcode,
    normalize_money,
    parse_quantity_deal,
)
from .text_cleanup import fix_ocr_digits

# Денежное число: 129,90 · 129.90 · 1 299,90 · 129
MONEY_BODY = r"(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d+)(?:[.,]\d{1,2})?"

KOP_RE = re.compile(
    rf"({MONEY_BODY})\s*(?:₽|руб\.?|р\.)?\s*(\d{{1,2}})\s*коп\.?",
    re.IGNORECASE,
)
DATE_RE = re.compile(r"\b\d{1,2}[./]\d{1,2}[./]\d{2,4}\b")
PERCENT_RE = re.compile(r"\d+(?:[.,]\d+)?\s*%")
UNIT_RE = re.compile(
    r"\d+(?:[.,]\d+)?\s*"
    r"(?:(?:кг|г|гр|мл|л|см|мм|шт|уп|таб|капс|дюйм(?:а|ов)?)\b|[\"″”])",
    re.IGNORECASE,
)
BARCODE_TOKEN_RE = re.compile(r"(?<!\d)(?:\d[ \u00a0\-]?){8,14}(?!\d)")
MONEY_RE = re.compile(MONEY_BODY)

NOISE_LINE_RE = re.compile(
    r"^\s*(?:цена|акция|скидка|старая|обычная|розничная|по\s+карте|"
    r"клубная|спецпредложение|выгодно|шк|штрихкод|артикул|дата|фото)\b",
    re.IGNORECASE,
)
NAME_PRICE_RE = re.compile(rf"{MONEY_BODY}\s*(?:₽|руб\.?|р\.)", re.IGNORECASE)


class PriceParser:
    """Разбирает строки OCR в структуру `ParsedPriceTag`."""

    # ------------------------------------------------------------------
    # Публичный API
    # ------------------------------------------------------------------
    def parse(
        self,
        lines: Sequence[str] | Sequence[tuple[str, float]],
        decoded_barcode: Optional[str] = None,
        decoded_format: str = "",
        decoder_notes: Optional[Sequence[str]] = None,
    ) -> ParsedPriceTag:
        prepared = self._prepare_lines(lines)
        texts = [text for text, _ in prepared]
        reasons: list[str] = list(decoder_notes or [])

        barcode, barcode_source, barcode_reasons = self._resolve_barcode(
            decoded_barcode, texts
        )
        reasons.extend(barcode_reasons)

        candidates = self._extract_candidates(texts)
        retail, second, second_type, condition, old, unit, price_reasons = (
            self._assign_prices(candidates, texts)
        )
        reasons.extend(price_reasons)

        name = self._extract_name(texts)
        if not name:
            reasons.append("Наименование не найдено — введите вручную по фото")

        confidence = self._average_confidence(prepared)
        if confidence is not None and confidence < 0.55:
            reasons.append(
                "Низкая уверенность OCR — проверьте цифры по фотографии"
            )

        return ParsedPriceTag(
            barcode=barcode,
            barcode_source=barcode_source,
            name=name,
            retail_price=retail,
            second_price=second,
            second_price_type=second_type,
            second_price_condition=condition,
            price_unit=unit,
            old_price=old,
            candidates=candidates,
            reasons=self._dedupe(reasons),
            confidence=confidence,
            raw_text="\n".join(texts),
        )

    def validate_confirmation(
        self,
        barcode: Optional[str],
        name: Optional[str],
        retail_price: Optional[Decimal],
        second_price: Optional[Decimal],
        second_price_type: SecondPriceType,
        second_price_condition: str = "",
    ) -> tuple[list[str], list[str]]:
        """Проверяет строку перед подтверждением.

        Возвращает (блокирующие_ошибки, предупреждения). Подтвердить
        можно только строку с проверенным ШК, названием и хотя бы
        одной ценой с ясным назначением (раздел 2 ТЗ).
        """
        errors: list[str] = []
        warnings: list[str] = []

        if not (name or "").strip():
            errors.append("Не заполнено наименование товара")

        if barcode:
            code = normalize_barcode(str(barcode))
            if not code:
                errors.append("ШК должен состоять из 8, 12, 13 или 14 цифр")
            elif not is_valid_barcode(code):
                errors.append(
                    "ШК не прошёл проверку контрольной цифры — сверьте с фото"
                )
        else:
            errors.append("Не указан штрихкод — введите вручную или переснимите")

        prices = [p for p in (retail_price, second_price) if p is not None]
        if not prices:
            errors.append("Нужна хотя бы одна цена")
        for price in prices:
            if price <= 0:
                errors.append("Цена должна быть больше нуля")

        if second_price is not None:
            if second_price_type == SecondPriceType.NONE:
                errors.append("Укажите тип второй цены (акция, по карте, за количество)")
            if (
                second_price_type == SecondPriceType.QUANTITY
                and not (second_price_condition or "").strip()
            ):
                errors.append("Укажите условие акции, например «за 2 шт.»")

        if (
            retail_price is not None
            and second_price is not None
            and second_price > retail_price
        ):
            warnings.append(
                "Вторая цена больше обычной — проверьте назначение цен по фото"
            )
        return errors, warnings

    # ------------------------------------------------------------------
    # Подготовка строк
    # ------------------------------------------------------------------
    @staticmethod
    def _prepare_lines(
        lines: Sequence[str] | Sequence[tuple[str, float]]
    ) -> list[tuple[str, Optional[float]]]:
        prepared: list[tuple[str, Optional[float]]] = []
        for item in lines:
            if isinstance(item, str):
                text, confidence = item, None
            elif isinstance(item, (tuple, list)) and len(item) >= 2:
                text, confidence = str(item[0]), float(item[1])
            else:  # TextBlock и подобные объекты
                text = str(getattr(item, "text", ""))
                raw_conf = getattr(item, "confidence", None)
                confidence = float(raw_conf) if raw_conf is not None else None
            text = (text or "").strip()
            if text:
                prepared.append((fix_ocr_digits(text), confidence))
        return prepared

    @staticmethod
    def _average_confidence(
        prepared: list[tuple[str, Optional[float]]]
    ) -> Optional[float]:
        values = [conf for _, conf in prepared if conf is not None]
        if not values:
            return None
        return round(sum(values) / len(values), 3)

    # ------------------------------------------------------------------
    # Штрихкод
    # ------------------------------------------------------------------
    def _resolve_barcode(
        self, decoded: Optional[str], texts: list[str]
    ) -> tuple[Optional[str], str, list[str]]:
        reasons: list[str] = []
        norms: list[str] = []
        for text in texts:
            for match in BARCODE_TOKEN_RE.finditer(text):
                code = normalize_barcode(match.group(0))
                if code and code not in norms:
                    norms.append(code)

        printed = next((c for c in norms if is_valid_barcode(c)), None)
        if printed is None and norms:
            printed = norms[0]

        decoded_code = normalize_barcode(decoded) if decoded else None
        if decoded_code:
            if is_valid_barcode(decoded_code):
                if printed and printed != decoded_code:
                    reasons.append(
                        "Цифры ШК на ценнике не совпадают со считанным кодом — "
                        "сверьте вручную"
                    )
                return decoded_code, "decoder", reasons
            reasons.append(
                "Считанный ШК не прошёл проверку контрольной цифры — проверьте"
            )
            return decoded_code, "decoder", reasons

        if printed:
            if not is_valid_barcode(printed):
                reasons.append(
                    "Напечатанный ШК не прошёл проверку контрольной цифры — проверьте"
                )
            return printed, "printed", reasons

        reasons.append(
            "ШК не найден — введите вручную или сделайте отдельный снимок кода"
        )
        return None, "", reasons

    # ------------------------------------------------------------------
    # Цены
    # ------------------------------------------------------------------
    def _extract_candidates(self, texts: list[str]) -> list[PriceCandidate]:
        candidates: list[PriceCandidate] = []
        for index, text in enumerate(texts):
            label = detect_price_label(text)
            if label == "discount":
                label = ""

            deal = parse_quantity_deal(text)
            if deal is not None:
                count, total = deal
                candidates.append(
                    PriceCandidate(
                        value=total,
                        role="quantity",
                        raw=f"{count} за {total}",
                        line=text,
                        label=f"за {count} шт.",
                        quantity=count,
                    )
                )
                continue

            masked = text
            kopecks = KOP_RE.search(masked)
            if kopecks:
                whole = normalize_money(kopecks.group(1))
                if whole is not None:
                    value = (whole + Decimal(kopecks.group(2)) / Decimal(100)).quantize(
                        Decimal("0.01")
                    )
                    candidates.append(
                        PriceCandidate(
                            value=value,
                            role=self._role(index, label, texts),
                            raw=kopecks.group(0),
                            line=text,
                            label=label,
                        )
                    )
                masked = (
                    masked[: kopecks.start()] + " " * (kopecks.end() - kopecks.start())
                    + masked[kopecks.end():]
                )

            masked = BARCODE_TOKEN_RE.sub(" ", masked)
            masked = DATE_RE.sub(" ", masked)
            masked = PERCENT_RE.sub(" ", masked)
            masked = UNIT_RE.sub(" ", masked)

            for match in MONEY_RE.finditer(masked):
                raw = match.group(0)
                value = normalize_money(raw)
                if value is None:
                    continue
                if (
                    "," not in raw
                    and "." not in raw
                    and len(raw.replace(" ", "")) > 6
                ):
                    continue
                candidates.append(
                    PriceCandidate(
                        value=value,
                        role=self._role(index, label, texts),
                        raw=raw,
                        line=text,
                        label=label,
                    )
                )
        return candidates

    @staticmethod
    def _role(index: int, label: str, texts: list[str]) -> str:
        if label in {"retail", "card", "promo", "old", "kg"}:
            return label
        # Подпись может стоять отдельной строкой над ценой.
        for neighbour in (index - 1, index + 1):
            if 0 <= neighbour < len(texts):
                other = detect_price_label(texts[neighbour])
                if other == "discount":
                    continue
                if other in {"retail", "card", "promo", "old", "kg"}:
                    if not MONEY_RE.search(texts[neighbour]):
                        return other
        return "unknown"

    def _assign_prices(
        self, candidates: list[PriceCandidate], texts: list[str]
    ) -> tuple[
        Optional[Decimal],
        Optional[Decimal],
        SecondPriceType,
        str,
        Optional[Decimal],
        str,
        list[str],
    ]:
        reasons: list[str] = []
        retail_c = self._first(candidates, "retail")
        card_c = self._first(candidates, "card")
        promo_c = self._first(candidates, "promo")
        quantity_c = self._first(candidates, "quantity")
        old_c = self._first(candidates, "old")
        kg_c = self._first(candidates, "kg")
        unknown = [c for c in candidates if c.role == "unknown"]

        retail: Optional[Decimal] = None
        second: Optional[Decimal] = None
        second_type = SecondPriceType.NONE
        condition = ""
        old = old_c.value if old_c else None
        unit = self._detect_unit(texts)
        retail_from_kg = False

        # --- обычная цена ---
        if retail_c is not None:
            retail = retail_c.value
            if len(unknown) == 1:
                reasons.append(
                    "На ценнике есть число без подписи — проверьте, не цена ли это"
                )
        elif card_c is None and promo_c is None and quantity_c is None:
            if len(unknown) == 1:
                retail = unknown[0].value
            elif len(unknown) > 1:
                reasons.append(
                    "Несколько чисел без подписей — уточните, какая цена обычная"
                )
            elif kg_c is not None:
                retail = kg_c.value
                unit = "кг"
                retail_from_kg = True
        elif quantity_c is not None and len(unknown) == 1:
            # «89,90» рядом с «2 за 150» — это обычная цена за штуку.
            retail = unknown[0].value
            if card_c is None and promo_c is None:
                pass
            else:
                reasons.append(
                    "Есть обычная цена и специальная — проверьте назначение"
                )
        elif (card_c is not None or promo_c is not None) and len(unknown) == 1:
            reasons.append(
                "Есть цена без подписи и специальная цена — "
                "уточните, какая цена обычная"
            )

        if retail is None and old is not None and card_c is None and promo_c is None:
            reasons.append(
                "Видна только старая цена — текущую цену нужно уточнить по фото"
            )

        # --- вторая цена ---
        specials = [c for c in (card_c, promo_c, quantity_c) if c is not None]
        if card_c is not None:
            second = card_c.value
            second_type = SecondPriceType.CARD
        elif promo_c is not None:
            second = promo_c.value
            second_type = SecondPriceType.PROMO
        elif quantity_c is not None:
            second = quantity_c.value
            second_type = SecondPriceType.QUANTITY
            condition = quantity_c.label or (
                f"за {quantity_c.quantity} шт." if quantity_c.quantity else ""
            )
        if len(specials) > 1:
            reasons.append(
                "На ценнике несколько специальных цен — выберите основную вручную"
            )

        # --- проверки ---
        if not candidates:
            reasons.append("Цены не найдены — проверьте фото или введите вручную")
        for value in (retail, second):
            if value is not None and value <= 0:
                reasons.append("Нулевая цена — проверьте по фото")
        if (
            retail is not None
            and second is not None
            and second > retail
        ):
            reasons.append(
                "Вторая цена больше обычной — проверьте назначение цен"
            )
        if old is not None and retail is not None and old == retail:
            reasons.append("Старая и обычная цена совпадают — проверьте")

        # Цена за кг — служебная, если основная цена относится к упаковке.
        if retail_from_kg:
            unit = "кг"
        elif kg_c is not None and retail is not None:
            unit = "шт"

        return retail, second, second_type, condition, old, unit, self._dedupe(reasons)

    @staticmethod
    def _first(
        candidates: list[PriceCandidate], role: str
    ) -> Optional[PriceCandidate]:
        return next((c for c in candidates if c.role == role), None)

    @staticmethod
    def _detect_unit(texts: list[str]) -> str:
        joined = " ".join(texts).lower().replace("\u00a0", " ")
        if re.search(r"за\s*(?:1\s*)?кг|/\s*кг|цена\s*за\s*кг", joined):
            return "кг"
        if re.search(r"за\s*100\s*г|/\s*100\s*г", joined):
            return "100 г"
        if re.search(r"за\s*(?:1\s*)?л(?:итр)?|/\s*л\b|цена\s*за\s*л", joined):
            return "л"
        if re.search(r"за\s*100\s*мл|/\s*100\s*мл", joined):
            return "100 мл"
        return "шт"

    # ------------------------------------------------------------------
    # Наименование
    # ------------------------------------------------------------------
    def _extract_name(self, texts: list[str]) -> Optional[str]:
        groups: list[list[str]] = []
        current: list[str] = []
        for text in texts:
            candidate = self._name_line(text)
            if candidate:
                current.append(candidate)
            elif current:
                groups.append(current)
                current = []
        if current:
            groups.append(current)
        if not groups:
            return None

        def letters(group: list[str]) -> int:
            return sum(ch.isalpha() for line in group for ch in line)

        best = max(groups, key=letters)
        name = " ".join(best[:3])[:160].strip()
        return name or None

    def _name_line(self, text: str) -> Optional[str]:
        cleaned = text.strip()
        if not cleaned or NOISE_LINE_RE.match(cleaned):
            return None
        cleaned = BARCODE_TOKEN_RE.sub(" ", cleaned)
        cleaned = NAME_PRICE_RE.sub(" ", cleaned)
        label = detect_price_label(cleaned)
        # «Сыр Российский 45%» — это название, а не строка скидки.
        if label and label != "discount":
            return None
        letters = sum(ch.isalpha() for ch in cleaned)
        digits = sum(ch.isdigit() for ch in cleaned)
        if letters < 3 or letters <= digits:
            return None
        return re.sub(r"\s+", " ", cleaned).strip(" .,-—•")

    # ------------------------------------------------------------------
    @staticmethod
    def _dedupe(items: list[str]) -> list[str]:
        result: list[str] = []
        for item in items:
            if item and item not in result:
                result.append(item)
        return result
