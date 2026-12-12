"""Streamlit-приложение «Мониторинг цен конкурентов».

Запуск на компьютере:
    .venv\\Scripts\\python.exe -m streamlit run app.py

Доступ с телефона по Wi-Fi:
    run_phone.bat  →  http://<IP-компьютера>:8501
"""

from __future__ import annotations

import socket
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd
import streamlit as st
from PIL import Image

from price_monitor.barcode import BarcodeScanner
from price_monitor.config import (
    DATA_DIR,
    DB_PATH,
    DEMO_DIR,
    EXPORTS_DIR,
    MAX_FILE_MB,
    MAX_PIXELS,
    PROJECT_ROOT,
    resolve_data_path,
)
from price_monitor.db import DatabaseManager
from price_monitor.demo import generate_demo_images
from price_monitor.export import ExcelReportBuilder
from price_monitor.importer import FolderImporter
from price_monitor.models import PhotoStatus, SecondPriceType, money
from price_monitor.ocr_engine import TextRecognizer
from price_monitor.ocr_models import download_cyrillic_model, model_ready
from price_monitor.pipeline import ProcessingService
from price_monitor.price_parser import PriceParser
from price_monitor.price_rules import (
    detect_price_label,
    gtin_check_digit,
    is_valid_barcode,
    normalize_barcode,
    normalize_money,
    parse_quantity_deal,
)

st.set_page_config(
    page_title="Мониторинг цен",
    page_icon="🏷️",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
      .block-container {padding-top: 1.6rem; max-width: 1150px;}
      .stButton > button {min-height: 2.6rem;}
      @media (max-width: 820px) {
        [data-testid="stHorizontalBlock"] {flex-direction: column; gap: .55rem;}
        [data-testid="column"] {width: 100% !important; flex: 1 1 auto !important; min-width: 0 !important;}
        .block-container {padding-left: .7rem; padding-right: .7rem;}
        h1 {font-size: 1.55rem !important;}
      }
    </style>
    """,
    unsafe_allow_html=True,
)

STATUS_LABELS = {
    "review": "На проверке",
    "error": "Ошибки",
    "reshoot": "Нужна пересъёмка",
    "excluded": "Исключено",
    "confirmed": "Подтверждено",
    "queued": "В очереди",
    "all": "Все",
}
ROLE_LABELS = {
    "retail": "обычная",
    "card": "по карте",
    "promo": "акция",
    "quantity": "за количество",
    "old": "старая",
    "kg": "за кг",
    "unknown": "без подписи",
}


# ---------------------------------------------------------------------------
# Кэшированные ресурсы
# ---------------------------------------------------------------------------
@st.cache_resource
def get_db() -> DatabaseManager:
    return DatabaseManager()


@st.cache_resource
def get_scanner() -> BarcodeScanner:
    return BarcodeScanner()


@st.cache_resource
def get_recognizer(engine: str) -> TextRecognizer:
    return TextRecognizer(engine)


def get_service(engine: str) -> ProcessingService:
    return ProcessingService(
        get_db(),
        get_scanner(),
        get_recognizer(engine),
        PriceParser(),
        use_demo_manifest=bool(st.session_state.get("use_demo_manifest", True)),
    )


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------
def set_flash(kind: str, text: str) -> None:
    st.session_state["_flash"] = (kind, text)


def render_flash() -> None:
    if "_flash" in st.session_state:
        kind, text = st.session_state.pop("_flash")
        getattr(st, kind)(text)


def local_ip() -> str:
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        sock.close()
        return ip
    except OSError:
        return "127.0.0.1"


def student_rules_status() -> dict[str, bool]:
    checks = {
        "normalize_barcode": lambda: normalize_barcode("4601234567893")
        == "4601234567893",
        "gtin_check_digit": lambda: gtin_check_digit("460123456789") == 3,
        "is_valid_barcode": lambda: is_valid_barcode("4601234567893") is True,
        "normalize_money": lambda: normalize_money("129,90") == Decimal("129.90"),
        "detect_price_label": lambda: detect_price_label("Цена по карте") == "card",
        "parse_quantity_deal": lambda: parse_quantity_deal("2 за 150")
        == (2, Decimal("150.00")),
    }
    result: dict[str, bool] = {}
    for name, check in checks.items():
        try:
            result[name] = bool(check())
        except Exception:
            result[name] = False
    return result


def parse_price_field(text: str) -> tuple[Decimal | None, str | None]:
    text = (text or "").strip()
    if not text:
        return None, None
    try:
        value = normalize_money(text)
    except Exception as exc:
        return None, f"Модуль правил цен ещё не готов: {exc}"
    if value is None:
        return None, f"Не удалось понять цену «{text}»"
    return value, None


def batch_label(batch) -> str:
    store = f" · {batch.store}" if batch.store else ""
    return f"#{batch.id} · {batch.competitor}{store} · {batch.observed_on}"


def require_batch(db: DatabaseManager):
    batch_id = st.session_state.get("active_batch_id")
    batch = db.get_batch(batch_id) if batch_id else None
    if batch is None:
        st.info(
            "Сначала создайте партию в разделе **«Партии»** — это один магазин "
            "конкурента и одна дата наблюдения."
        )
        return None
    return batch


def _package_version(name: str) -> str:
    try:
        from importlib.metadata import version

        return version(name)
    except Exception:
        return "не установлен"


# ---------------------------------------------------------------------------
# Страница 1. Партии
# ---------------------------------------------------------------------------
def page_batches(db: DatabaseManager) -> None:
    st.title("🏷️ Мониторинг цен конкурентов")
    st.caption(
        "Фото ценников → распознавание → проверка человеком → Excel. "
        "Всё локально, без облачных API."
    )

    with st.form("create_batch", clear_on_submit=False):
        st.subheader("Новая партия")
        col1, col2 = st.columns(2)
        competitor = col1.text_input("Конкурент", placeholder="Пятёрочка")
        store = col2.text_input("Магазин / адрес", placeholder="ул. Ленина, 10")
        col3, col4 = st.columns(2)
        observed_on = col3.date_input("Дата наблюдения", value=date.today())
        currency = col4.selectbox("Валюта", ["RUB"], format_func=lambda x: "₽ RUB")
        note = st.text_input("Примечание (необязательно)", placeholder="Акция недели")
        submitted = st.form_submit_button("Создать партию", type="primary")

        if submitted:
            if not competitor.strip():
                st.error("Укажите конкурента")
            elif not store.strip():
                st.error("Укажите магазин или адрес")
            else:
                batch_id = db.create_batch(
                    competitor, store, observed_on.isoformat(), currency, note
                )
                st.session_state["active_batch_id"] = batch_id
                set_flash("success", f"Партия #{batch_id} создана")
                st.rerun()

    batches = db.list_batches()
    if not batches:
        st.info("Партий пока нет. Создайте первую — поля выше.")
        return

    st.subheader("Сохранённые партии")
    rows = []
    for batch in batches:
        stats = db.stats(batch.id)
        rows.append(
            {
                "ID": batch.id,
                "Конкурент": batch.competitor,
                "Магазин": batch.store,
                "Дата": batch.observed_on,
                "Фото": stats["total"],
                "На проверке": stats["review_rows"],
                "Подтверждено": stats["confirmed_rows"],
            }
        )
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

    active = st.session_state.get("active_batch_id")
    labels = {batch_label(b): b.id for b in batches}
    options = list(labels)
    index = next(
        (i for i, label in enumerate(options) if labels[label] == active), 0
    )
    choice = st.selectbox("Активная партия", options, index=index)
    if st.button("Сделать активной", width="stretch"):
        st.session_state["active_batch_id"] = labels[choice]
        st.session_state["review_cursor"] = 0
        set_flash("success", f"Активная партия: {choice}")
        st.rerun()


# ---------------------------------------------------------------------------
# Страница 2. Импорт и распознавание
# ---------------------------------------------------------------------------
def page_import(db: DatabaseManager, engine: str) -> None:
    st.title("📥 Импорт и распознавание")
    batch = require_batch(db)
    if batch is None:
        return

    st.caption(f"Партия: **{batch_label(batch)}**")

    last_import = st.session_state.pop("_last_import", None)
    if last_import is not None:
        _show_import_outcome(last_import)
    last_summary = st.session_state.pop("_process_summary", None)
    if last_summary is not None:
        _show_process_summary(last_summary)

    stats = db.stats(batch.id)
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Фото", stats["total"])
    col2.metric("В очереди", stats["by_status"].get("queued", 0))
    col3.metric("На проверке", stats["review_rows"])
    col4.metric("Подтверждено", stats["confirmed_rows"])

    importer = FolderImporter(db)

    tab_folder, tab_phone, tab_camera = st.tabs(
        ["📁 Папка на ПК", "📱 С телефона", "📷 Камера"]
    )

    with tab_folder:
        st.write("Укажите папку, куда вы скопировали снимки с телефона.")
        folder = st.text_input(
            "Путь к папке",
            placeholder=r"C:\Users\Имя\Pictures\Ценники",
            key="import_folder_path",
        )
        recursive = st.checkbox("Включать вложенные папки", value=True)
        if st.button("Импортировать папку", type="primary", width="stretch"):
            if not folder.strip():
                st.error("Введите путь к папке")
            elif not Path(folder).expanduser().is_dir():
                st.error("Папка не найдена — проверьте путь")
            else:
                outcome = importer.import_folder(
                    batch.id, Path(folder).expanduser(), recursive=recursive
                )
                st.session_state["_last_import"] = outcome
                st.rerun()

    with tab_phone:
        st.write(
            "Загрузите 5–20 фото небольшими порциями. На телефоне откройте "
            f"`http://{local_ip()}:8501` в браузере (запуск — `run_phone.bat`)."
        )
        uploads = st.file_uploader(
            "Фотографии ценников",
            type=["jpg", "jpeg", "png"],
            accept_multiple_files=True,
            key="phone_uploads",
        )
        if st.button(
            "Импортировать выбранные",
            type="primary",
            width="stretch",
            disabled=not uploads,
        ):
            outcome = importer.import_uploads(batch.id, uploads or [])
            st.session_state["_last_import"] = outcome
            st.rerun()

    with tab_camera:
        st.write("Сделайте снимок камерой компьютера или телефона.")
        enable_camera = st.toggle("Включить камеру", value=False)
        if enable_camera:
            shot = st.camera_input("Снимок ценника")
            if shot is not None and st.button(
                "Импортировать снимок", type="primary", width="stretch"
            ):
                outcome = importer.import_uploads(
                    batch.id, [(f"camera_{date.today().isoformat()}.jpg", shot.getvalue())]
                )
                st.session_state["_last_import"] = outcome
                st.rerun()

    st.divider()
    st.subheader("Распознавание очереди")
    rules = student_rules_status()
    ready = all(rules.values())
    if not ready:
        done = sum(rules.values())
        st.warning(
            f"Твоя часть `price_rules.py` готова на {done}/6. "
            "Пока не реализованы все функции, распознавание отключено — "
            "иначе партия уйдёт в ошибки."
        )
        with st.expander("Что именно не готово"):
            for name, ok in rules.items():
                st.write(("✅ " if ok else "❌ ") + f"`{name}`")

    recognizer = get_recognizer(engine)
    scanner = get_scanner()
    if not recognizer.available:
        st.info(
            "OCR не установлен — будет работать демо-режим на демонстрационных "
            "ценниках или ручной ввод. Установка: `pip install rapidocr-onnxruntime`."
        )
    elif "кириллица" not in recognizer.model_note:
        st.warning(
            "Подключена базовая модель OCR без кириллицы: она читает цифры, "
            "но русские названия распознаёт плохо. Скачайте модель на вкладке "
            "**«Настройки»** (около 9 МБ)."
        )
    if not scanner.available:
        st.info("zxing-cpp не установлен — ШК можно вводить вручную.")

    col_a, col_b = st.columns([1, 1])
    start = col_a.button(
        "▶️ Распознать очередь",
        type="primary",
        width="stretch",
        disabled=not ready or stats["by_status"].get("queued", 0) == 0,
    )
    retry = col_b.button(
        "🔁 Повторить ошибки",
        width="stretch",
        disabled=not ready or stats["by_status"].get("error", 0) == 0,
    )

    if retry:
        for photo in db.list_photos(batch.id, status="error", limit=100_000):
            db.update_photo_status(photo.id, PhotoStatus.QUEUED)
        set_flash("info", "Ошибочные файлы возвращены в очередь")
        st.rerun()

    if start:
        service = get_service(engine)
        progress = st.progress(0.0)
        status_line = st.empty()

        def on_progress(done: int, total: int, name: str) -> None:
            progress.progress(done / max(total, 1))
            status_line.caption(f"{done} из {total} · {name}")

        summary = service.process_batch(batch.id, progress=on_progress)
        st.session_state["_process_summary"] = summary
        st.rerun()

    with st.expander("🎬 Демо-данные для защиты (18 примеров из ТЗ)"):
        st.write(
            "Генератор создаст ценники со всеми контрольными случаями: обычный, "
            "акция, «2 за 150», цена по карте, за кг, ведущий ноль, блик и т.д."
        )
        st.toggle(
            "Для демо-ценников брать эталонный текст из манифеста",
            value=True,
            key="use_demo_manifest",
            help=(
                "Так защита проекта не зависит от качества OCR. Настоящие "
                "фотографии всё равно распознаются моделью."
            ),
        )
        col_demo1, col_demo2 = st.columns(2)
        if col_demo1.button("Сгенерировать ценники", width="stretch"):
            created = generate_demo_images()
            st.success(f"Создано {len(created)} картинок в `{DEMO_DIR / 'images'}`")
        if col_demo2.button(
            "Создать демо-партию", type="primary", width="stretch"
        ):
            generate_demo_images()
            demo_id = db.create_batch(
                "Демо-конкурент", "Демо-магазин", date.today().isoformat(),
                note="Партия для защиты проекта",
            )
            outcome = importer.import_folder(demo_id, DEMO_DIR / "images")
            st.session_state["active_batch_id"] = demo_id
            set_flash(
                "success",
                f"Демо-партия #{demo_id}: {outcome.as_text()}",
            )
            st.rerun()

    _show_queue_table(db, batch.id)


def _show_import_outcome(outcome) -> None:
    if outcome.accepted:
        st.success(f"Импорт: {outcome.as_text()}")
    else:
        st.warning(f"Импорт: {outcome.as_text()}")
    if outcome.duplicates:
        st.info("Дубликаты (уже есть в партии): " + ", ".join(outcome.duplicates[:10]))
    if outcome.rejected:
        with st.expander(f"Отклонённые файлы: {len(outcome.rejected)}"):
            for name, reason in outcome.rejected[:50]:
                st.write(f"• **{name}** — {reason}")


def _show_process_summary(summary) -> None:
    if summary.total == 0:
        st.info("В очереди не было фотографий.")
    elif summary.failed:
        st.warning(
            f"Обработано: {summary.processed}, ошибок: {summary.failed}. "
            "Подробности — на листе «На проверку»."
        )
        with st.expander("Ошибки обработки"):
            for name, message in summary.details[:50]:
                st.write(f"• **{name}** — {message}")
    else:
        st.success(f"Готово: {summary.processed} фото. Переходите к проверке.")


def _show_queue_table(db: DatabaseManager, batch_id: int) -> None:
    photos = db.list_photos(batch_id, limit=100)
    if not photos:
        return
    with st.expander(f"Последние файлы партии ({len(photos)})"):
        rows = [
            {
                "ID": photo.id,
                "Файл": photo.filename,
                "Статус": photo.status.label,
                "Размер": f"{photo.width}×{photo.height}" if photo.width else "—",
            }
            for photo in photos
        ]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


# ---------------------------------------------------------------------------
# Страница 3. Проверка
# ---------------------------------------------------------------------------
def page_review(db: DatabaseManager) -> None:
    st.title("🔍 Проверка строк")
    batch = require_batch(db)
    if batch is None:
        return

    filter_col, search_col = st.columns([1, 1.4])
    status_key = filter_col.selectbox(
        "Фильтр",
        list(STATUS_LABELS),
        index=0,
        format_func=lambda key: STATUS_LABELS[key],
        key="review_status_filter",
    )
    search = search_col.text_input(
        "Поиск по ШК или имени файла", key="review_search"
    )

    photos = db.list_photos(
        batch.id,
        status=None if status_key == "all" else status_key,
        search=search,
        limit=100,
    )
    if not photos:
        st.info("В этом фильтре пока нет фотографий.")
        return

    cursor = int(st.session_state.get("review_cursor", 0))
    cursor = max(0, min(cursor, len(photos) - 1))
    st.session_state["review_cursor"] = cursor

    nav1, nav2, nav3 = st.columns([1, 2, 1])
    if nav1.button("⬅️ Назад", width="stretch", disabled=cursor == 0):
        st.session_state["review_cursor"] = cursor - 1
        st.rerun()
    if nav3.button(
        "Вперёд ➡️",
        width="stretch",
        disabled=cursor >= len(photos) - 1,
    ):
        st.session_state["review_cursor"] = cursor + 1
        st.rerun()
    labels = {
        p.id: f"#{p.id} · {p.filename} · {p.status.label}" for p in photos
    }
    chosen_id = nav2.selectbox(
        "Фотография",
        [p.id for p in photos],
        index=cursor,
        format_func=lambda pid: labels[pid],
        label_visibility="collapsed",
    )
    st.session_state["review_cursor"] = [p.id for p in photos].index(chosen_id)

    photo = next(p for p in photos if p.id == chosen_id)
    observation = db.get_observation(photo.id)

    left, right = st.columns([1.05, 1])
    with left:
        _render_photo(photo)
        if observation and observation.raw_text:
            with st.expander("Распознанный текст"):
                st.code(observation.raw_text)
        if observation and observation.candidates:
            with st.expander("Кандидаты цен (служебные данные)"):
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "Цена": money(c.value),
                                "Роль": ROLE_LABELS.get(c.role, c.role),
                                "Строка": c.line,
                                "Условие": c.label,
                            }
                            for c in observation.candidates
                        ]
                    ),
                    hide_index=True,
                    width="stretch",
                )

    with right:
        st.subheader("Четыре поля")
        if observation is None:
            st.warning(
                "Для этого файла нет результата распознавания. "
                "Заполните поля вручную и подтвердите."
            )
        elif observation.reasons:
            st.warning(
                "Проверьте по фото:\n\n"
                + "\n".join(f"• {reason}" for reason in observation.reasons)
            )
        else:
            st.caption("Автоматических замечаний нет. Сверьте данные глазами.")

        if observation:
            stamp = observation.updated_at
            default_type = observation.second_price_type
            default_condition = observation.second_price_condition
            default_unit = observation.price_unit
            default_old = money(observation.old_price)
            confidence = observation.confidence
        else:
            stamp = "new"
            default_type = SecondPriceType.NONE
            default_condition = ""
            default_unit = "шт"
            default_old = ""
            confidence = None

        barcode_text = st.text_input(
            "ШК",
            value=(observation.barcode if observation else "") or "",
            key=f"bc_{photo.id}_{stamp}",
            placeholder="8, 12, 13 или 14 цифр",
        )
        name_text = st.text_input(
            "Наименование",
            value=(observation.name if observation else "") or "",
            key=f"name_{photo.id}_{stamp}",
        )
        price1, price2 = st.columns(2)
        retail_text = price1.text_input(
            "Розничная цена",
            value=money(observation.retail_price) if observation else "",
            key=f"retail_{photo.id}_{stamp}",
            placeholder="129,90",
        )
        second_text = price2.text_input(
            "Акционная / вторая цена",
            value=money(observation.second_price) if observation else "",
            key=f"second_{photo.id}_{stamp}",
            placeholder="89,90",
        )
        type_col, cond_col = st.columns([1, 1.2])
        second_type = type_col.selectbox(
            "Тип второй цены",
            list(SecondPriceType),
            index=list(SecondPriceType).index(default_type),
            format_func=lambda value: value.label,
            key=f"type_{photo.id}_{stamp}",
        )
        condition = cond_col.text_input(
            "Условие акции",
            value=default_condition,
            key=f"cond_{photo.id}_{stamp}",
            placeholder="за 2 шт.",
        )
        unit_col, old_col = st.columns(2)
        unit = unit_col.text_input(
            "Единица цены",
            value=default_unit,
            key=f"unit_{photo.id}_{stamp}",
            placeholder="шт / кг / 100 г",
        )
        old_price_text = old_col.text_input(
            "Старая цена (контекст)",
            value=default_old,
            key=f"old_{photo.id}_{stamp}",
            placeholder="159,90",
        )

        if confidence is not None:
            st.caption(f"Уверенность OCR: {confidence:.0%}")
        if observation and observation.engine_name:
            st.caption(
                f"Движок: {observation.engine_name} {observation.engine_version}"
            )

        if barcode_text.strip():
            try:
                candidate_code = normalize_barcode(barcode_text)
            except Exception:
                candidate_code = None
            if candidate_code:
                duplicates = db.find_by_barcode(
                    batch.id, candidate_code,
                    exclude_obs_id=observation.id if observation else None,
                )
                if duplicates:
                    st.info(
                        "Возможный дубль ШК: "
                        + "; ".join(
                            f"{d['filename']} — {money(Decimal(str(d['retail_price']))) if d['retail_price'] else '—'}"
                            for d in duplicates[:4]
                        )
                    )

        if photo.error:
            st.error(photo.error)

        action1, action2, action3 = st.columns(3)
        confirm = action1.button(
            "✅ Подтвердить", type="primary", width="stretch"
        )
        reshoot = action2.button("📷 Переснять", width="stretch")
        exclude = action3.button("🚫 Исключить", width="stretch")

        if confirm:
            retail, error1 = parse_price_field(retail_text)
            second, error2 = parse_price_field(second_text)
            old_price, error3 = parse_price_field(old_price_text)
            field_errors = [e for e in (error1, error2, error3) if e]

            try:
                code = normalize_barcode(barcode_text) if barcode_text.strip() else None
            except Exception as exc:
                code = None
                field_errors.append(f"Не удалось проверить ШК: {exc}")

            validation_errors: list[str] = []
            warnings: list[str] = []
            if not field_errors:
                try:
                    validation_errors, warnings = PriceParser().validate_confirmation(
                        code, name_text, retail, second, second_type, condition
                    )
                except Exception as exc:
                    validation_errors = [
                        f"Проверка недоступна, пока не готов price_rules.py: {exc}"
                    ]

            all_errors = field_errors + validation_errors
            if all_errors:
                st.error("Нельзя подтвердить:\n\n" + "\n".join(f"• {e}" for e in all_errors))
            else:
                fields = {
                    "barcode": code,
                    "barcode_source": (
                        observation.barcode_source
                        if observation and code == observation.barcode
                        else "manual"
                    ),
                    "name": name_text.strip(),
                    "retail_price": retail,
                    "second_price": second,
                    "second_price_type": second_type,
                    "second_price_condition": condition.strip(),
                    "price_unit": unit.strip() or "шт",
                    "old_price": old_price,
                }
                if observation is not None:
                    db.confirm_observation(observation.id, fields)
                else:
                    from price_monitor.models import ParsedPriceTag

                    parsed = ParsedPriceTag(
                        barcode=code,
                        barcode_source="manual",
                        name=name_text.strip(),
                        retail_price=retail,
                        second_price=second,
                        second_price_type=second_type,
                        second_price_condition=condition.strip(),
                        price_unit=unit.strip() or "шт",
                        old_price=old_price,
                    )
                    obs_id = db.save_observation(photo.id, parsed)
                    db.confirm_observation(obs_id, fields)
                set_flash("success", f"Строка «{name_text.strip()}» подтверждена")
                if status_key == "all":
                    st.session_state["review_cursor"] = cursor + 1
                st.rerun()

        if reshoot or exclude:
            new_status = PhotoStatus.RESHOOT if reshoot else PhotoStatus.EXCLUDED
            if observation is not None:
                db.set_observation_status(observation.id, new_status)
            else:
                db.update_photo_status(photo.id, new_status)
            set_flash("info", f"Файл отмечен: {new_status.label}")
            st.rerun()


def _render_photo(photo) -> None:
    path = resolve_data_path(photo.stored_path)
    if not path.exists():
        st.error(f"Файл не найден: {path}")
        return
    try:
        image = Image.open(path)
        rotation = int(st.session_state.get(f"rot_{photo.id}", 0))
        if rotation:
            image = image.rotate(-rotation, expand=True)
        st.image(image, width="stretch", caption=photo.filename)
        if st.button("🔄 Повернуть на 90°", key=f"rotate_{photo.id}"):
            st.session_state[f"rot_{photo.id}"] = (rotation + 90) % 360
            st.rerun()
    except Exception as exc:
        st.error(f"Не удалось открыть изображение: {exc}")


# ---------------------------------------------------------------------------
# Страница 4. Excel
# ---------------------------------------------------------------------------
def page_export(db: DatabaseManager) -> None:
    st.title("📊 Выгрузка Excel")
    batch = require_batch(db)
    if batch is None:
        return

    stats = db.stats(batch.id)
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Фото", stats["total"])
    col2.metric("Подтверждено строк", stats["confirmed_rows"])
    col3.metric("На проверке", stats["review_rows"])
    col4.metric("Ошибки", stats["by_status"].get("error", 0))

    rows = db.observations_for_export(batch.id, only_status="confirmed")
    st.subheader("Предпросмотр листа «Результат»")
    if rows:
        preview = pd.DataFrame(
            [
                {
                    "ШК": row["barcode"] or "",
                    "Наименование": row["name"] or "",
                    "Розничная цена": row["retail_price"] or "",
                    "Акционная / вторая цена": row["second_price"] or "",
                }
                for row in rows
            ]
        )
        st.dataframe(preview, hide_index=True, width="stretch")
    else:
        st.info("Подтверждённых строк пока нет. Проверьте фотографии в разделе «Проверка».")

    st.write(
        "В файле будет четыре листа: **Результат** (4 колонки), **Контекст**, "
        "**На проверку** (все спорные случаи и ошибки) и **Партия** (статистика)."
    )

    key = f"excel_bytes_{batch.id}"
    if st.button("Сформировать Excel", type="primary", width="stretch"):
        builder = ExcelReportBuilder(db)
        st.session_state[key] = builder.build_bytes(batch.id)
        st.success("Файл готов — кнопка скачивания ниже.")

    if key in st.session_state:
        filename = (
            f"monitoring_{batch.competitor[:20]}_{batch.id}_"
            f"{date.today().isoformat()}.xlsx"
        ).replace(" ", "_")
        st.download_button(
            "⬇️ Скачать Excel",
            data=st.session_state[key],
            file_name=filename,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
        )
        if st.button("💾 Сохранить копию в data/exports", width="stretch"):
            path = ExcelReportBuilder(db).save_to_file(batch.id)
            st.success(f"Сохранено: `{path}`")

    if stats["review_rows"]:
        st.caption(
            f"⚠️ {stats['review_rows']} строк ещё не подтверждены — они попадут "
            "на лист «На проверку», а не в основной результат."
        )


# ---------------------------------------------------------------------------
# Страница 5. Настройки и о проекте
# ---------------------------------------------------------------------------
def page_settings(db: DatabaseManager, engine: str) -> None:
    st.title("⚙️ Настройки и о проекте")

    st.subheader("Движки распознавания")
    recognizer = get_recognizer(engine)
    scanner = get_scanner()
    col1, col2 = st.columns(2)
    with col1:
        st.write("**OCR**")
        st.write(f"Движок: {recognizer.name}")
        st.write(f"Версия: {recognizer.version}")
        st.write(f"Модель: {recognizer.model_note or '—'}")
        st.write("Статус: " + ("✅ готов" if recognizer.available else "❌ не установлен"))
        if recognizer.error:
            st.caption(recognizer.error)
    with col2:
        st.write("**Штрихкоды**")
        st.write("Движок: zxing-cpp")
        st.write(f"Версия: {scanner.version}")
        st.write("Статус: " + ("✅ готов" if scanner.available else "❌ не установлен"))

    st.subheader("Модель кириллицы")
    if model_ready():
        st.success(
            "Кириллическая модель подключена. Русские названия распознаются."
        )
    else:
        st.warning(
            "Скачана только базовая модель: цифры она читает, но русские "
            "названия — плохо. Модель занимает около 9 МБ и скачивается один раз."
        )
        if st.button("⬇️ Скачать модель кириллицы", type="primary"):
            progress = st.progress(0.0, text="Скачивание…")

            def on_progress(done: int, total: int) -> None:
                if total:
                    progress.progress(min(done / total, 1.0))

            try:
                download_cyrillic_model(on_progress)
            except Exception as exc:
                st.error(f"Не удалось скачать модель: {exc}")
            else:
                get_recognizer.clear()
                st.success("Модель скачана — перезапустите распознавание.")
                st.rerun()

    st.subheader("Твоя часть проекта — price_rules.py")
    rules = student_rules_status()
    st.progress(
        sum(rules.values()) / len(rules),
        text=f"Готово {sum(rules.values())} из {len(rules)} функций",
    )
    for name, ok in rules.items():
        st.write(("✅ " if ok else "❌ ") + f"`{name}`")

    st.subheader("Пути и ограничения")
    st.code(
        f"Проект: {PROJECT_ROOT}\n"
        f"Данные: {DATA_DIR}\n"
        f"База:   {DB_PATH}\n"
        f"Фото:   {DATA_DIR / 'originals'}\n"
        f"Экспорт:{EXPORTS_DIR}\n"
        f"Лимит файла: {MAX_FILE_MB:g} МБ\n"
        f"Лимит пикселей: {MAX_PIXELS:,}",
        language="text",
    )

    st.subheader("Доступ с телефона")
    st.write(
        f"Запустите `run_phone.bat` и откройте на телефоне "
        f"`http://{local_ip()}:8501` (телефон и ПК в одной Wi-Fi сети). "
        "Страницу можно добавить на главный экран браузера."
    )

    st.subheader("Версии библиотек")
    versions = pd.DataFrame(
        [
            ("streamlit", _package_version("streamlit")),
            ("openpyxl", _package_version("openpyxl")),
            ("rapidocr-onnxruntime", _package_version("rapidocr-onnxruntime")),
            ("zxing-cpp", _package_version("zxing-cpp")),
            ("Pillow", _package_version("Pillow")),
            ("pandas", _package_version("pandas")),
        ],
        columns=["Пакет", "Версия"],
    )
    st.dataframe(versions, hide_index=True, width="stretch")

    st.subheader("Лицензии")
    st.write(
        "Проект распространяется по лицензии **MIT**. "
        "RapidOCR и zxing-cpp — Apache-2.0, Streamlit — Apache-2.0, "
        "openpyxl — MIT. Полный список: `docs/THIRD_PARTY_LICENSES.md`."
    )

    st.subheader("Демо-данные")
    if st.button("Пересоздать 18 демонстрационных ценников", width="stretch"):
        created = generate_demo_images()
        st.success(f"Создано {len(created)} файлов в `{DEMO_DIR / 'images'}`")


# ---------------------------------------------------------------------------
# Навигация
# ---------------------------------------------------------------------------
def main() -> None:
    db = get_db()
    engine = "rapidocr"

    st.sidebar.title("🏷️ Мониторинг цен")
    pages = [
        "1. Партии",
        "2. Импорт и распознавание",
        "3. Проверка",
        "4. Excel",
        "5. Настройки",
    ]
    page = st.sidebar.radio("Раздел", pages, key="nav")

    batches = db.list_batches()
    if batches:
        labels = {batch_label(batch): batch.id for batch in batches}
        options = list(labels)
        current = st.session_state.get("active_batch_id")
        index = next(
            (i for i, label in enumerate(options) if labels[label] == current), 0
        )
        choice = st.sidebar.selectbox("Активная партия", options, index=index)
        if labels[choice] != current:
            st.session_state["active_batch_id"] = labels[choice]
            st.session_state["review_cursor"] = 0
        stats = db.stats(labels[choice])
        st.sidebar.caption(
            f"Фото: {stats['total']} · на проверке: {stats['review_rows']} · "
            f"подтверждено: {stats['confirmed_rows']}"
        )
    else:
        st.sidebar.caption("Партий пока нет")

    rules = student_rules_status()
    if not all(rules.values()):
        st.sidebar.warning(
            f"Твоя часть price_rules.py: {sum(rules.values())}/6 функций готово"
        )

    with st.sidebar.expander("Как пользоваться"):
        st.write(
            "1. Создайте партию.\n"
            "2. Импортируйте фото (папка или телефон).\n"
            "3. Нажмите «Распознать очередь».\n"
            "4. Проверьте строки и подтвердите.\n"
            "5. Скачайте Excel."
        )

    render_flash()

    if page == pages[0]:
        page_batches(db)
    elif page == pages[1]:
        page_import(db, engine)
    elif page == pages[2]:
        page_review(db)
    elif page == pages[3]:
        page_export(db)
    else:
        page_settings(db, engine)


if __name__ == "__main__":
    main()
