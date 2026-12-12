"""Тесты базы данных: партии, дубли, наблюдения, правки, статистика."""

from __future__ import annotations

from decimal import Decimal

from price_monitor.models import (
    ParsedPriceTag,
    PhotoStatus,
    PriceCandidate,
    SecondPriceType,
)


def _parsed(**overrides) -> ParsedPriceTag:
    data = dict(
        barcode="4601234567893",
        barcode_source="decoder",
        name="Сыр «Российский» 45%",
        retail_price=Decimal("129.90"),
        second_price=None,
        second_price_type=SecondPriceType.NONE,
        price_unit="шт",
        reasons=["Проверить по фото"],
        candidates=[
            PriceCandidate(value=Decimal("129.90"), role="unknown", raw="129,90")
        ],
    )
    data.update(overrides)
    return ParsedPriceTag(**data)


def test_create_and_list_batches(db) -> None:
    batch_id = db.create_batch("Пятёрочка", "ул. Ленина, 10", "2026-12-12")
    batch = db.get_batch(batch_id)
    assert batch is not None
    assert batch.competitor == "Пятёрочка"
    assert batch.currency == "RUB"
    assert [b.id for b in db.list_batches()] == [batch_id]


def test_duplicate_photo_by_checksum(db) -> None:
    batch_id = db.create_batch("Магнит", "Мира, 5", "2026-12-12")
    first_id, created = db.add_photo(
        batch_id, "a.jpg", "originals/a.jpg", "checksum-1", 100, 200
    )
    assert created is True
    second_id, created_again = db.add_photo(
        batch_id, "b.jpg", "originals/b.jpg", "checksum-1", 100, 200
    )
    assert created_again is False
    assert second_id == first_id
    assert db.count_photos(batch_id) == 1


def test_save_confirm_and_edit_history(db) -> None:
    batch_id = db.create_batch("Лента", "Советская, 1", "2026-12-12")
    photo_id, _ = db.add_photo(
        batch_id, "tag.jpg", "originals/tag.jpg", "checksum-2", 300, 200
    )
    obs_id = db.save_observation(
        photo_id, _parsed(), raw_text="Сыр\n129,90", engine_name="fake", engine_version="1"
    )
    observation = db.get_observation(photo_id)
    assert observation is not None
    assert observation.retail_price == Decimal("129.90")
    assert observation.reasons == ["Проверить по фото"]
    assert db.get_photo(photo_id).status == PhotoStatus.REVIEW
    assert db.stats(batch_id)["review_rows"] == 1

    db.confirm_observation(
        obs_id,
        {
            "barcode": "4601234567893",
            "name": "Сыр «Российский» 45%",
            "retail_price": Decimal("119.90"),
            "second_price": None,
            "second_price_type": SecondPriceType.NONE,
            "second_price_condition": "",
            "price_unit": "шт",
            "old_price": None,
        },
    )
    confirmed = db.get_observation_by_id(obs_id)
    assert confirmed is not None
    assert confirmed.status == PhotoStatus.CONFIRMED
    assert confirmed.retail_price == Decimal("119.90")
    assert db.get_photo(photo_id).status == PhotoStatus.CONFIRMED
    history = db.edit_history(obs_id)
    assert any(item["field"] == "retail_price" for item in history)
    assert db.stats(batch_id)["confirmed_rows"] == 1


def test_prices_are_stored_as_text_and_keep_leading_zero(db) -> None:
    batch_id = db.create_batch("Дикси", "Гагарина, 3", "2026-12-12")
    photo_id, _ = db.add_photo(batch_id, "tag.jpg", "originals/tag.jpg", "checksum-3")
    db.save_observation(
        photo_id,
        _parsed(barcode="0460123456786", retail_price=Decimal("39.90")),
    )
    observation = db.get_observation(photo_id)
    assert observation is not None
    assert observation.barcode == "0460123456786"
    assert observation.retail_price == Decimal("39.90")


def test_find_by_barcode_and_statuses(db) -> None:
    batch_id = db.create_batch("Пятёрочка", "Ленина, 10", "2026-12-12")
    photo1, _ = db.add_photo(batch_id, "a.jpg", "a.jpg", "sum-a")
    photo2, _ = db.add_photo(batch_id, "b.jpg", "b.jpg", "sum-b")
    obs1 = db.save_observation(photo1, _parsed())
    db.save_observation(photo2, _parsed(retail_price=Decimal("119.90")))

    found = db.find_by_barcode(batch_id, "4601234567893")
    assert len(found) == 2
    others = db.find_by_barcode(batch_id, "4601234567893", exclude_obs_id=obs1)
    assert len(others) == 1
    assert others[0]["retail_price"] == "119.90"

    db.set_observation_status(obs1, PhotoStatus.RESHOOT)
    assert db.get_photo(photo1).status == PhotoStatus.RESHOOT
    db.reset_processing(batch_id)
    assert db.get_photo(photo1).status == PhotoStatus.RESHOOT
