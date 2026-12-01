"""
Tests for POST /<record>/<id>/restore: undoing a retire (REQ-26).
"""

import shutil

import pytest

from app.config import Config
from tests.conftest import _REAL_DB
from tests.route_helpers import *  # noqa: F403  (DALE, JESS, load_app, run_sql, retire, ...)

app = load_app("stock_daddy_api_main_restore_routes")


@pytest.fixture
def fresh_db(monkeypatch, tmp_path):
    path = tmp_path / "stockdaddy_restore_routes.db"
    shutil.copyfile(_REAL_DB, path)
    monkeypatch.setattr(Config, "DB_PATH", str(path))
    return path


@pytest.fixture
def client(fresh_db):
    return app.test_client()


def restore(client, word, record_id, user_id=DALE):
    return client.post(f"/{word}/{record_id}/restore", json={"user_id": user_id})


def is_retired(path, table, column, record_id):
    return one_value(path, f"SELECT retired FROM {table} WHERE {column} = ?", (record_id,)) is not None


def test_restore_an_item(client, fresh_db):
    assert retire(client, "items", 1).status_code == 200
    resp = restore(client, "items", 1)
    assert resp.status_code == 200 and resp.get_json()["retired"] is None
    assert not is_retired(fresh_db, "item", "item_id", 1)
    ids = [i["id"] for i in client.get("/reports/items", query_string={"user_id": DALE}).get_json()]
    assert 1 in ids


def test_restore_keeps_history(client, fresh_db):
    before = one_value(fresh_db, "SELECT COUNT(*) FROM item_movement WHERE item_id = 1")
    retire(client, "items", 1)
    restore(client, "items", 1)
    assert one_value(fresh_db, "SELECT COUNT(*) FROM item_movement WHERE item_id = 1") == before


def test_restore_an_empty_building(client, fresh_db):
    building = add_empty_building(fresh_db)
    assert retire(client, "buildings", building).status_code == 200
    assert restore(client, "buildings", building).status_code == 200
    assert not is_retired(fresh_db, "building", "building_id", building)


def test_restore_room_storage_and_business(client, fresh_db):
    building = add_empty_building(fresh_db)
    room = run_sql(fresh_db, "INSERT INTO room (building_id, location) VALUES (?, 'Back')", (building,))
    unit = run_sql(fresh_db, "INSERT INTO storage (room_id, storage_type) VALUES (?, 'Bin')", (room,))
    for word, rid in (("storages", unit), ("rooms", room)):
        assert retire(client, word, rid).status_code == 200
    # Room first, then the storage unit inside it.
    assert restore(client, "rooms", room).status_code == 200
    assert restore(client, "storages", unit).status_code == 200
    business = run_sql(fresh_db, "INSERT INTO business (owner_id, name) VALUES (1, 'Spare Co')")
    run_sql(fresh_db, "INSERT INTO business_member (owner_id, business_id, role) VALUES (1, ?, 'owner')",
            (business,))
    assert retire(client, "businesses", business).status_code == 200
    assert restore(client, "businesses", business).status_code == 200


def test_cant_restore_into_a_retired_parent(client, fresh_db):
    building = add_empty_building(fresh_db)
    room = run_sql(fresh_db, "INSERT INTO room (building_id, location) VALUES (?, 'Back')", (building,))
    assert retire(client, "rooms", room).status_code == 200
    assert retire(client, "buildings", building).status_code == 200
    assert_error(restore(client, "rooms", room), 409, "its building is retired")
    assert restore(client, "buildings", building).status_code == 200
    assert restore(client, "rooms", room).status_code == 200


def test_cant_restore_something_not_retired(client):
    assert_error(restore(client, "items", 1), 409, "isn't retired")


def test_restore_is_owner_only(client):
    retire(client, "items", 1)
    assert restore(client, "items", 1, JESS).status_code == 403


def test_restore_hides_from_strangers(client, fresh_db):
    retire(client, "items", 1)
    assert restore(client, "items", 1, add_person(fresh_db)).status_code == 404


def test_restore_unknown_record(client):
    assert restore(client, "items", 999999).status_code == 404


def test_restore_requires_user_id(client):
    retire(client, "items", 1)
    assert client.post("/items/1/restore", json={}).status_code == 400
