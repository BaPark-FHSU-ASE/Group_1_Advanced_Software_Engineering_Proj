"""
Tests for retiring a record together with everything inside it
(POST /<record>/<id>/retire with "cascade": true), and for Restore bringing
that same batch back.
"""

import shutil

import pytest

from app.config import Config
from tests.conftest import _REAL_DB
from tests.route_helpers import *  # noqa: F403  (DALE, JESS, load_app, run_sql, one_value, ...)

app = load_app("stock_daddy_api_main_cascade_retire_routes")


@pytest.fixture
def fresh_db(monkeypatch, tmp_path):
    path = tmp_path / "stockdaddy_cascade_retire.db"
    shutil.copyfile(_REAL_DB, path)
    monkeypatch.setattr(Config, "DB_PATH", str(path))
    return path


@pytest.fixture
def client(fresh_db):
    return app.test_client()


def cascade(client, word, record_id, user_id=DALE):
    return client.post(f"/{word}/{record_id}/retire", json={"user_id": user_id, "cascade": True})


def restore(client, word, record_id, user_id=DALE):
    return client.post(f"/{word}/{record_id}/restore", json={"user_id": user_id})


def active(path, table, where, params=()):
    return one_value(path, f"SELECT COUNT(*) FROM {table} WHERE retired IS NULL AND {where}", params)


def items_in_room(path, room_id):
    return active(path, "item", "storage_id IN (SELECT storage_id FROM storage WHERE room_id = ?)", (room_id,))


def test_without_cascade_a_full_room_is_still_refused(client):
    # NF-REQ-13 still holds for a plain retire
    assert retire(client, "rooms", 1).status_code == 409


def test_cascade_retires_the_room_and_everything_in_it(client, fresh_db):
    items_before = items_in_room(fresh_db, 1)
    units_before = active(fresh_db, "storage", "room_id = 1")
    assert items_before and units_before

    resp = cascade(client, "rooms", 1)
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["retired"] is not None
    assert body["retired_inside"] == {"storage_units": units_before, "items": items_before}
    assert items_in_room(fresh_db, 1) == 0
    assert active(fresh_db, "storage", "room_id = 1") == 0


def test_cascade_keeps_movement_history(client, fresh_db):
    before = one_value(fresh_db, "SELECT COUNT(*) FROM item_movement")
    assert cascade(client, "rooms", 1).status_code == 200
    assert one_value(fresh_db, "SELECT COUNT(*) FROM item_movement") == before


def test_cascade_items_leave_lists_and_reports(client, fresh_db):
    assert cascade(client, "rooms", 1).status_code == 200
    storages = first_column(fresh_db, "SELECT storage_id FROM storage WHERE room_id = 1")
    choices = ids_of(client.get("/reports/storage_choices", query_string={"user_id": DALE}), "id")
    assert not set(storages) & set(choices)


def test_restore_brings_back_the_whole_batch(client, fresh_db):
    items_before = items_in_room(fresh_db, 1)
    assert cascade(client, "rooms", 1).status_code == 200
    assert restore(client, "rooms", 1).status_code == 200
    assert items_in_room(fresh_db, 1) == items_before
    assert active(fresh_db, "room", "room_id = 1") == 1


def test_restore_leaves_things_retired_on_their_own_retired(client, fresh_db):
    # An item retired separately before the room should stay retired.
    item_id = one_value(
        fresh_db,
        "SELECT item_id FROM item WHERE retired IS NULL AND storage_id IN "
        "(SELECT storage_id FROM storage WHERE room_id = 1) LIMIT 1",
    )
    assert retire(client, "items", item_id).status_code == 200
    assert cascade(client, "rooms", 1).status_code == 200
    assert restore(client, "rooms", 1).status_code == 200
    assert one_value(fresh_db, "SELECT retired FROM item WHERE item_id = ?", (item_id,)) is not None


def test_cascade_a_building(client, fresh_db):
    assert retire(client, "buildings", 1).status_code == 409
    resp = cascade(client, "buildings", 1)
    assert resp.status_code == 200 and resp.get_json()["retired_inside"]["rooms"] >= 1
    assert active(fresh_db, "room", "building_id = 1") == 0
    assert restore(client, "buildings", 1).status_code == 200
    assert active(fresh_db, "room", "building_id = 1") >= 1


def test_cascade_a_business_and_restore_it(client, fresh_db):
    buildings = active(fresh_db, "building", "business_id = 1")
    items = active(fresh_db, "item", "1 = 1")
    assert cascade(client, "businesses", 1).status_code == 200
    assert active(fresh_db, "building", "business_id = 1") == 0
    # Everything that sits in a storage unit is retired
    assert active(fresh_db, "item", "storage_id IS NOT NULL") == 0
    assert restore(client, "businesses", 1).status_code == 200
    assert active(fresh_db, "building", "business_id = 1") == buildings
    assert active(fresh_db, "item", "1 = 1") == items


def test_cascade_a_storage_unit(client, fresh_db):
    assert active(fresh_db, "item", "storage_id = 1")
    assert cascade(client, "storages", 1).status_code == 200
    assert active(fresh_db, "item", "storage_id = 1") == 0


def test_cascade_on_an_empty_record_is_fine(client, fresh_db):
    building = add_empty_building(fresh_db)
    resp = cascade(client, "buildings", building)
    assert resp.status_code == 200 and resp.get_json()["retired_inside"] == {}


def test_cascade_must_be_true_or_false(client):
    resp = client.post("/rooms/1/retire", json={"user_id": DALE, "cascade": "yes"})
    assert_error(resp, 400, "cascade must be true or false")


def test_cascade_is_owner_only(client, fresh_db):
    assert cascade(client, "rooms", 1, JESS).status_code == 403
    assert items_in_room(fresh_db, 1) > 0
