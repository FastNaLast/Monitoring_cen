"""Работа с SQLite: партии, фотографии, наблюдения и история правок.

Класс `DatabaseManager` — единственное место, где приложение общается
с базой. Каждый метод открывает короткое соединение, поэтому им можно
пользоваться и из Streamlit, и из фонового обработчика.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

from .config import DB_PATH, ensure_dirs, now_iso
from .models import (
    Batch,
    Observation,
    ParsedPriceTag,
    Photo,
    PhotoStatus,
    PriceCandidate,
    SecondPriceType,
    parse_decimal,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    competitor   TEXT NOT NULL,
    store        TEXT NOT NULL,
    observed_on  TEXT NOT NULL,
    currency     TEXT NOT NULL DEFAULT 'RUB',
    note         TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS photos (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id     INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    filename     TEXT NOT NULL,
    stored_path  TEXT NOT NULL,
    checksum     TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'queued',
    error        TEXT,
    width        INTEGER,
    height       INTEGER,
    created_at   TEXT NOT NULL,
    UNIQUE (batch_id, checksum)
);

CREATE TABLE IF NOT EXISTS observations (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    photo_id                INTEGER NOT NULL UNIQUE REFERENCES photos(id) ON DELETE CASCADE,
    barcode                 TEXT,
    barcode_source          TEXT NOT NULL DEFAULT '',
    name                    TEXT,
    retail_price            TEXT,
    second_price            TEXT,
    second_price_type       TEXT NOT NULL DEFAULT 'none',
    second_price_condition  TEXT NOT NULL DEFAULT '',
    price_unit              TEXT NOT NULL DEFAULT 'шт',
    old_price               TEXT,
    candidates_json         TEXT NOT NULL DEFAULT '[]',
    raw_text                TEXT NOT NULL DEFAULT '',
    engine_name             TEXT NOT NULL DEFAULT '',
    engine_version          TEXT NOT NULL DEFAULT '',
    confidence              REAL,
    reasons_json            TEXT NOT NULL DEFAULT '[]',
    status                  TEXT NOT NULL DEFAULT 'review',
    confirmed_at            TEXT,
    updated_at              TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS edits (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    observation_id  INTEGER NOT NULL REFERENCES observations(id) ON DELETE CASCADE,
    field           TEXT NOT NULL,
    old_value       TEXT,
    new_value       TEXT,
    editor          TEXT NOT NULL DEFAULT 'operator',
    edited_at       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_photos_batch_status
    ON photos (batch_id, status);
CREATE INDEX IF NOT EXISTS idx_observations_barcode
    ON observations (barcode);
"""

EDITABLE_FIELDS = (
    "barcode",
    "name",
    "retail_price",
    "second_price",
    "second_price_type",
    "second_price_condition",
    "price_unit",
    "old_price",
)


def _json_default(value: Any) -> str:
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"Нельзя сериализовать {type(value)!r}")


class DatabaseManager:
    """Тонкая обёртка над SQLite с доменными методами."""

    def __init__(self, path: str | Path = DB_PATH) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
            ensure_dirs()
        self.init_schema()

    # ------------------------------------------------------------------
    # Соединение и схема
    # ------------------------------------------------------------------
    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            if self.path != ":memory:":
                conn.execute("PRAGMA journal_mode = WAL")

    # ------------------------------------------------------------------
    # Партии
    # ------------------------------------------------------------------
    def create_batch(
        self,
        competitor: str,
        store: str,
        observed_on: str,
        currency: str = "RUB",
        note: str = "",
    ) -> int:
        with self.connect() as conn:
            cur = conn.execute(
                """INSERT INTO batches
                   (competitor, store, observed_on, currency, note, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (competitor.strip(), store.strip(), observed_on,
                 currency.strip() or "RUB", note.strip(), now_iso()),
            )
            return int(cur.lastrowid)

    def list_batches(self) -> list[Batch]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM batches ORDER BY id DESC"
            ).fetchall()
        return [self._row_to_batch(r) for r in rows]

    def get_batch(self, batch_id: int) -> Optional[Batch]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM batches WHERE id = ?", (batch_id,)
            ).fetchone()
        return self._row_to_batch(row) if row else None

    @staticmethod
    def _row_to_batch(row: sqlite3.Row) -> Batch:
        return Batch(
            id=row["id"],
            competitor=row["competitor"],
            store=row["store"],
            observed_on=row["observed_on"],
            currency=row["currency"],
            note=row["note"],
            created_at=row["created_at"],
        )

    # ------------------------------------------------------------------
    # Фотографии
    # ------------------------------------------------------------------
    def add_photo(
        self,
        batch_id: int,
        filename: str,
        stored_path: str,
        checksum: str,
        width: Optional[int] = None,
        height: Optional[int] = None,
    ) -> tuple[int, bool]:
        """Добавляет фото. Возвращает (id, создано_ли).

        Повторный файл с той же контрольной суммой в той же партии
        не создаёт новую запись (раздел 4 ТЗ).
        """
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT id FROM photos WHERE batch_id = ? AND checksum = ?",
                (batch_id, checksum),
            ).fetchone()
            if existing:
                return int(existing["id"]), False
            cur = conn.execute(
                """INSERT INTO photos
                   (batch_id, filename, stored_path, checksum, status,
                    width, height, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (batch_id, filename, stored_path, checksum,
                 PhotoStatus.QUEUED.value, width, height, now_iso()),
            )
            return int(cur.lastrowid), True

    def find_photo_by_checksum(self, batch_id: int, checksum: str) -> Optional[Photo]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM photos WHERE batch_id = ? AND checksum = ?",
                (batch_id, checksum),
            ).fetchone()
        return self._row_to_photo(row) if row else None

    def get_photo(self, photo_id: int) -> Optional[Photo]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM photos WHERE id = ?", (photo_id,)
            ).fetchone()
        return self._row_to_photo(row) if row else None

    def list_photos(
        self,
        batch_id: int,
        status: Optional[str] = None,
        search: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> list[Photo]:
        sql = "SELECT * FROM photos WHERE batch_id = ?"
        params: list[Any] = [batch_id]
        if status and status != "all":
            sql += " AND status = ?"
            params.append(status)
        if search.strip():
            sql += """ AND (filename LIKE ? OR id IN (
                          SELECT photo_id FROM observations
                          WHERE barcode LIKE ?))"""
            like = f"%{search.strip()}%"
            params.extend([like, like])
        sql += " ORDER BY id LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_photo(r) for r in rows]

    def count_photos(self, batch_id: int, status: Optional[str] = None) -> int:
        sql = "SELECT COUNT(*) AS n FROM photos WHERE batch_id = ?"
        params: list[Any] = [batch_id]
        if status and status != "all":
            sql += " AND status = ?"
            params.append(status)
        with self.connect() as conn:
            return int(conn.execute(sql, params).fetchone()["n"])

    @staticmethod
    def _row_to_photo(row: sqlite3.Row) -> Photo:
        return Photo(
            id=row["id"],
            batch_id=row["batch_id"],
            filename=row["filename"],
            stored_path=row["stored_path"],
            checksum=row["checksum"],
            status=PhotoStatus(row["status"]),
            error=row["error"],
            width=row["width"],
            height=row["height"],
            created_at=row["created_at"],
        )

    def update_photo_status(
        self, photo_id: int, status: PhotoStatus, error: Optional[str] = None
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE photos SET status = ?, error = ? WHERE id = ?",
                (status.value, error, photo_id),
            )

    def reset_processing(self, batch_id: int) -> None:
        """Возвращает «зависшие» в обработке фото обратно в очередь."""
        with self.connect() as conn:
            conn.execute(
                "UPDATE photos SET status = ? WHERE batch_id = ? AND status = ?",
                (PhotoStatus.QUEUED.value, batch_id, PhotoStatus.PROCESSING.value),
            )

    # ------------------------------------------------------------------
    # Наблюдения
    # ------------------------------------------------------------------
    def save_observation(
        self,
        photo_id: int,
        parsed: ParsedPriceTag,
        raw_text: str = "",
        engine_name: str = "",
        engine_version: str = "",
    ) -> int:
        """Сохраняет результат распознавания (upsert по photo_id)."""
        candidates = json.dumps(
            [c.to_dict() for c in parsed.candidates],
            ensure_ascii=False,
            default=_json_default,
        )
        reasons = json.dumps(parsed.reasons, ensure_ascii=False)
        status = PhotoStatus.REVIEW.value
        stamp = now_iso()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id FROM observations WHERE photo_id = ?", (photo_id,)
            ).fetchone()
            if row:
                conn.execute(
                    """UPDATE observations SET
                       barcode=?, barcode_source=?, name=?,
                       retail_price=?, second_price=?, second_price_type=?,
                       second_price_condition=?, price_unit=?, old_price=?,
                       candidates_json=?, raw_text=?, engine_name=?,
                       engine_version=?, confidence=?, reasons_json=?,
                       status=?, updated_at=?
                       WHERE photo_id=?""",
                    (
                        parsed.barcode, parsed.barcode_source, parsed.name,
                        self._money_to_text(parsed.retail_price),
                        self._money_to_text(parsed.second_price),
                        parsed.second_price_type.value,
                        parsed.second_price_condition, parsed.price_unit,
                        self._money_to_text(parsed.old_price),
                        candidates, raw_text or parsed.raw_text,
                        engine_name, engine_version, parsed.confidence,
                        reasons, status, stamp, photo_id,
                    ),
                )
                obs_id = int(row["id"])
            else:
                cur = conn.execute(
                    """INSERT INTO observations
                       (photo_id, barcode, barcode_source, name, retail_price,
                        second_price, second_price_type, second_price_condition,
                        price_unit, old_price, candidates_json, raw_text,
                        engine_name, engine_version, confidence, reasons_json,
                        status, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        photo_id, parsed.barcode, parsed.barcode_source,
                        parsed.name, self._money_to_text(parsed.retail_price),
                        self._money_to_text(parsed.second_price),
                        parsed.second_price_type.value,
                        parsed.second_price_condition, parsed.price_unit,
                        self._money_to_text(parsed.old_price),
                        candidates, raw_text or parsed.raw_text,
                        engine_name, engine_version, parsed.confidence,
                        reasons, status, stamp,
                    ),
                )
                obs_id = int(cur.lastrowid)
            conn.execute(
                "UPDATE photos SET status = ?, error = NULL WHERE id = ?",
                (status, photo_id),
            )
        return obs_id

    @staticmethod
    def _money_to_text(value: Optional[Decimal]) -> Optional[str]:
        if value is None:
            return None
        return f"{value:.2f}"

    def get_observation(self, photo_id: int) -> Optional[Observation]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM observations WHERE photo_id = ?", (photo_id,)
            ).fetchone()
        return self._row_to_observation(row) if row else None

    def get_observation_by_id(self, obs_id: int) -> Optional[Observation]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM observations WHERE id = ?", (obs_id,)
            ).fetchone()
        return self._row_to_observation(row) if row else None

    @staticmethod
    def _row_to_observation(row: sqlite3.Row) -> Observation:
        raw_candidates = json.loads(row["candidates_json"] or "[]")
        candidates = [
            PriceCandidate(
                value=Decimal(str(item.get("value", "0"))),
                role=item.get("role", "unknown"),
                raw=item.get("raw", ""),
                line=item.get("line", ""),
                label=item.get("label", ""),
                quantity=item.get("quantity"),
            )
            for item in raw_candidates
        ]
        return Observation(
            id=row["id"],
            photo_id=row["photo_id"],
            barcode=row["barcode"],
            barcode_source=row["barcode_source"],
            name=row["name"],
            retail_price=parse_decimal(row["retail_price"]),
            second_price=parse_decimal(row["second_price"]),
            second_price_type=SecondPriceType(row["second_price_type"]),
            second_price_condition=row["second_price_condition"],
            price_unit=row["price_unit"],
            old_price=parse_decimal(row["old_price"]),
            candidates=candidates,
            raw_text=row["raw_text"],
            engine_name=row["engine_name"],
            engine_version=row["engine_version"],
            confidence=row["confidence"],
            reasons=json.loads(row["reasons_json"] or "[]"),
            status=PhotoStatus(row["status"]),
            confirmed_at=row["confirmed_at"],
            updated_at=row["updated_at"],
        )

    def update_observation(
        self,
        obs_id: int,
        fields: dict[str, Any],
        editor: str = "operator",
    ) -> None:
        """Обновляет поля наблюдения и пишет историю правок."""
        clean: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in EDITABLE_FIELDS:
                continue
            if key in ("retail_price", "second_price", "old_price"):
                clean[key] = self._money_to_text(value)
            elif key == "second_price_type":
                clean[key] = (
                    value.value if isinstance(value, SecondPriceType) else str(value)
                )
            else:
                clean[key] = value
        if not clean:
            return

        with self.connect() as conn:
            old = conn.execute(
                "SELECT * FROM observations WHERE id = ?", (obs_id,)
            ).fetchone()
            if old is None:
                raise KeyError(f"Наблюдение {obs_id} не найдено")
            stamp = now_iso()
            for key, value in clean.items():
                if str(old[key] or "") != str(value or ""):
                    conn.execute(
                        """INSERT INTO edits
                           (observation_id, field, old_value, new_value,
                            editor, edited_at)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        (obs_id, key, old[key], value, editor, stamp),
                    )
            assignments = ", ".join(f"{key} = ?" for key in clean)
            conn.execute(
                f"UPDATE observations SET {assignments}, updated_at = ? WHERE id = ?",
                (*clean.values(), stamp, obs_id),
            )

    def confirm_observation(
        self, obs_id: int, fields: dict[str, Any], editor: str = "operator"
    ) -> None:
        self.update_observation(obs_id, fields, editor=editor)
        stamp = now_iso()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT photo_id FROM observations WHERE id = ?", (obs_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"Наблюдение {obs_id} не найдено")
            conn.execute(
                """UPDATE observations
                   SET status = ?, confirmed_at = ?, updated_at = ?
                   WHERE id = ?""",
                (PhotoStatus.CONFIRMED.value, stamp, stamp, obs_id),
            )
            conn.execute(
                "UPDATE photos SET status = ?, error = NULL WHERE id = ?",
                (PhotoStatus.CONFIRMED.value, row["photo_id"]),
            )

    def set_observation_status(
        self, obs_id: int, status: PhotoStatus, note: Optional[str] = None
    ) -> None:
        stamp = now_iso()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT photo_id FROM observations WHERE id = ?", (obs_id,)
            ).fetchone()
            if row is None:
                return
            conn.execute(
                "UPDATE observations SET status = ?, updated_at = ? WHERE id = ?",
                (status.value, stamp, obs_id),
            )
            conn.execute(
                "UPDATE photos SET status = ?, error = ? WHERE id = ?",
                (status.value, note, row["photo_id"]),
            )

    def edit_history(self, obs_id: int) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM edits WHERE observation_id = ? ORDER BY id",
                (obs_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Поиск, дубли, статистика и выгрузка
    # ------------------------------------------------------------------
    def find_by_barcode(
        self, batch_id: int, barcode: str, exclude_obs_id: Optional[int] = None
    ) -> list[dict[str, Any]]:
        """Ищет другие наблюдения с тем же ШК в партии (возможные дубли)."""
        sql = """SELECT o.id, o.barcode, o.name, o.retail_price, o.second_price,
                        p.filename, o.status
                 FROM observations o JOIN photos p ON p.id = o.photo_id
                 WHERE p.batch_id = ? AND o.barcode = ?"""
        params: list[Any] = [batch_id, barcode]
        if exclude_obs_id is not None:
            sql += " AND o.id <> ?"
            params.append(exclude_obs_id)
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def stats(self, batch_id: int) -> dict[str, Any]:
        with self.connect() as conn:
            by_status = {
                row["status"]: row["n"]
                for row in conn.execute(
                    "SELECT status, COUNT(*) AS n FROM photos WHERE batch_id = ? GROUP BY status",
                    (batch_id,),
                ).fetchall()
            }
            confirmed_rows = conn.execute(
                """SELECT COUNT(*) AS n FROM observations o
                   JOIN photos p ON p.id = o.photo_id
                   WHERE p.batch_id = ? AND o.status = ?""",
                (batch_id, PhotoStatus.CONFIRMED.value),
            ).fetchone()["n"]
            with_obs = conn.execute(
                """SELECT COUNT(*) AS n FROM observations o
                   JOIN photos p ON p.id = o.photo_id WHERE p.batch_id = ?""",
                (batch_id,),
            ).fetchone()["n"]
        total = sum(by_status.values())
        return {
            "total": total,
            "by_status": by_status,
            "confirmed_rows": int(confirmed_rows),
            "observations": int(with_obs),
             "review_rows": int(by_status.get(PhotoStatus.REVIEW.value, 0)),
        }

    def observations_for_export(
        self, batch_id: int, only_status: Optional[str] = None
    ) -> list[dict[str, Any]]:
        sql = """SELECT o.*, p.filename, p.stored_path, p.error AS photo_error,
                        b.competitor, b.store, b.observed_on, b.currency,
                        b.id AS batch_id
                 FROM observations o
                 JOIN photos p ON p.id = o.photo_id
                 JOIN batches b ON b.id = p.batch_id
                 WHERE p.batch_id = ?"""
        params: list[Any] = [batch_id]
        if only_status:
            sql += " AND o.status = ?"
            params.append(only_status)
        sql += " ORDER BY o.id"
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def pending_rows(self, batch_id: int) -> list[dict[str, Any]]:
        """Все неподтверждённые записи и файлы с ошибками."""
        sql = """SELECT p.id AS photo_id, p.filename, p.status AS photo_status,
                        p.error AS photo_error,
                        o.id AS obs_id, o.barcode, o.name, o.retail_price,
                        o.second_price, o.second_price_type, o.reasons_json,
                        o.raw_text, o.confidence
                 FROM photos p
                 LEFT JOIN observations o ON o.photo_id = p.id
                 WHERE p.batch_id = ? AND p.status <> ?
                 ORDER BY p.id"""
        with self.connect() as conn:
            rows = conn.execute(sql, (batch_id, PhotoStatus.CONFIRMED.value)).fetchall()
        return [dict(r) for r in rows]
