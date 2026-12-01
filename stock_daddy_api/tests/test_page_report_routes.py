"""
Tests for the page reports the frontend reads (frontend/API_CONTRACT.md):
/reports/dashboard, /reports/buildings/<id>, /reports/storages/<id>,
/reports/items, /reports/items/<id>, /reports/expired_items,
/reports/storage_choices.
"""

import shutil

import pytest

from app.config import Config
from tests.conftest import _REAL_DB
from tests.route_helpers import *  # noqa: F403  (DALE, JESS, load_app, run_sql, assert_error, ...)

app = load_app("stock_daddy_api_main_page_report_routes")

PAGE_REPORTS = [
    "/reports/dashboard",
    "/reports/buildings/1",
    "/reports/storages/1",
    "/reports/items",
    "/reports/items/1",
    "/reports/expired_items",
    "/reports/storage_choices",
]


@pytest.fixture
def fresh_db(monkeypatch, tmp_path):
    path = tmp_path / "stockdaddy_page_report_routes.db"
    shutil.copyfile(_REAL_DB, path)
    monkeypatch.setattr(Config, "DB_PATH", str(path))
    return path


@pytest.fixture
def client(fresh_db):
    return app.test_client()


def get(client, url, user_id=DALE):
    return client.get(url, query_string={"user_id": user_id})


def add_old_nail_gun(path, storage_id=1):
    # Nail Gun's service life in the seed data is 730 days
    return run_sql(
        path,
        "INSERT INTO item (item_type_id, storage_id, item_name, item_status, date_added) "
        "VALUES (1, ?, 'Old Nail Gun', 'In Storage', datetime('now', '-800 days'))",
        (storage_id,),
    )


# --- Every report ------------------------------------------------------------

@pytest.mark.parametrize("url", PAGE_REPORTS)
def test_requires_user_id(client, url):
    assert_error(client.get(url), 400, "user_id is required")


@pytest.mark.parametrize("url", PAGE_REPORTS)
def test_works_for_an_employee(client, url):
    assert get(client, url, JESS).status_code == 200


@pytest.mark.parametrize("url", [
    "/reports/buildings/1", "/reports/storages/1", "/reports/items/1",
])
def test_someone_elses_record_is_not_found(client, fresh_db, url):
    stranger = add_person(fresh_db)
    assert get(client, url, stranger).status_code == 404


@pytest.mark.parametrize("url", [
    "/reports/dashboard", "/reports/items", "/reports/expired_items",
    "/reports/storage_choices",
])
def test_lists_are_empty_for_a_stranger(client, fresh_db, url):
    stranger = add_person(fresh_db)
    assert get(client, url, stranger).get_json() == []


# --- Dashboard ---------------------------------------------------------------

def test_dashboard_shape_and_role(client):
    businesses = get(client, "/reports/dashboard").get_json()
    biz = businesses[0]
    assert biz["id"] == 1 and biz["role"] == "owner"
    building = biz["buildings"][0]
    for key in ("id", "name", "address", "street_address", "city", "state",
                "room_count", "storage_count", "item_count", "shortage_count", "rooms"):
        assert key in building
    storage = building["rooms"][0]["storages"][0]
    assert set(storage) == {"id", "name", "type", "item_count"}


def test_dashboard_shows_employee_role(client):
    assert get(client, "/reports/dashboard", JESS).get_json()[0]["role"] == "employee"


def test_dashboard_counts_match_storage_counts(client):
    for building in get(client, "/reports/dashboard").get_json()[0]["buildings"]:
        storages = [s for r in building["rooms"] for s in r["storages"]]
        assert building["storage_count"] == len(storages)
        assert building["item_count"] == sum(s["item_count"] for s in storages)


def test_dashboard_leaves_out_retired_buildings(client, fresh_db):
    empty = add_empty_building(fresh_db)
    assert retire(client, "buildings", empty).status_code == 200
    buildings = get(client, "/reports/dashboard").get_json()[0]["buildings"]
    assert empty not in [b["id"] for b in buildings]


def test_dashboard_storage_count_leaves_out_retired_items(client, fresh_db):
    item_id = run_sql(
        fresh_db,
        "INSERT INTO item (item_type_id, storage_id, item_name, item_status) "
        "VALUES (2, 1, 'Spare Compressor', 'In Storage')",
    )
    def locker_count():
        rooms = get(client, "/reports/buildings/1").get_json()["rooms"]
        return next(s for r in rooms for s in r["storages"] if s["id"] == 1)["item_count"]
    before = locker_count()
    assert retire(client, "items", item_id).status_code == 200
    assert locker_count() == before - 1


# --- Building ----------------------------------------------------------------

def test_building_report_shape(client):
    b = get(client, "/reports/buildings/1").get_json()
    assert b["id"] == 1 and b["business_id"] == 1 and b["role"] == "owner"
    assert b["rooms"] and b["compliance"]
    row = b["compliance"][0]
    assert set(row) == {"item_type_id", "item_type", "target", "on_hand", "available", "variance"}


def test_building_compliance_matches_the_compliance_report(client):
    building = get(client, "/reports/buildings/1").get_json()["compliance"]
    everywhere = [r for r in get(client, "/reports/compliance").get_json() if r["building_id"] == 1]
    assert sorted(r["variance"] for r in building) == sorted(r["variance"] for r in everywhere)


def test_missing_building_is_not_found(client):
    assert_error(get(client, "/reports/buildings/9999"), 404, "Building not found")


# --- Storage -----------------------------------------------------------------

def test_storage_report_lists_its_items(client, fresh_db):
    item_id = add_old_nail_gun(fresh_db)
    s = get(client, "/reports/storages/1").get_json()
    assert s["id"] == 1 and s["type"] == "Locker" and s["role"] == "owner"
    assert set(s["room"]) == {"id", "name"} and set(s["building"]) == {"id", "name"}
    item = next(i for i in s["items"] if i["id"] == item_id)
    assert item["expired"] is True and item["status"] == "In Storage"


# --- Items -------------------------------------------------------------------

def test_items_includes_in_transit_item(client):
    items = get(client, "/reports/items").get_json()
    transit = next(i for i in items if i["id"] == 92)
    assert transit["status"] == "In Transit" and transit["building"] == "In transit"


def test_items_flags_expired(client, fresh_db):
    item_id = add_old_nail_gun(fresh_db)
    items = {i["id"]: i for i in get(client, "/reports/items").get_json()}
    assert items[item_id]["expired"] is True


def test_items_leaves_out_retired(client, fresh_db):
    item_id = add_old_nail_gun(fresh_db)
    assert retire(client, "items", item_id).status_code == 200
    assert item_id not in ids_of(get(client, "/reports/items"), "id")


def test_item_detail_shape(client, fresh_db):
    item_id = add_old_nail_gun(fresh_db)
    item = get(client, f"/reports/items/{item_id}").get_json()
    assert item["item_type_id"] == 1 and item["storage_id"] == 1
    assert item["expired"] is True and item["days_over"] >= 70
    assert item["role"] == "owner"
    assert isinstance(item["movement_history"], list)


def test_item_detail_days_over_is_null_when_not_expired(client, fresh_db):
    item_id = run_sql(
        fresh_db,
        "INSERT INTO item (item_type_id, storage_id, item_name, item_status) "
        "VALUES (1, 1, 'New Nail Gun', 'In Storage')",
    )
    item = get(client, f"/reports/items/{item_id}").get_json()
    assert item["expired"] is False and item["days_over"] is None


def test_item_history_is_newest_first_after_a_status_change(client, fresh_db):
    item_id = run_sql(
        fresh_db,
        "INSERT INTO item (item_type_id, storage_id, item_name, item_status) "
        "VALUES (2, 1, 'Moving Compressor', 'In Storage')",
    )
    changed = client.post(f"/items/{item_id}/status",
                          json={"user_id": DALE, "status": "In Use"})
    assert changed.status_code == 200
    history = get(client, f"/reports/items/{item_id}").get_json()["movement_history"]
    assert history[0]["status_change"] == "In Storage → In Use"


def test_in_transit_item_detail(client):
    item = get(client, "/reports/items/92").get_json()
    assert item["storage_id"] is None and item["building"] == "In transit"


# --- Expired items and storage choices --------------------------------------

def test_expired_items_uses_id_key(client, fresh_db):
    item_id = add_old_nail_gun(fresh_db)
    rows = get(client, "/reports/expired_items").get_json()
    row = next(r for r in rows if r["id"] == item_id)
    assert set(row) == {"id", "name", "type", "status", "age_days",
                        "service_life_days", "days_over"}


def test_storage_choices_shape(client):
    choices = get(client, "/reports/storage_choices").get_json()
    assert choices and set(choices[0]) == {"id", "building", "label"}
    assert " / " in choices[0]["label"]


def test_storage_choices_leave_out_retired_storage(client, fresh_db):
    room_id = one_value(fresh_db, "SELECT room_id FROM storage WHERE storage_id = 1")
    storage_id = run_sql(
        fresh_db,
        "INSERT INTO storage (room_id, storage_type) VALUES (?, 'Bin')", (room_id,),
    )
    assert retire(client, "storages", storage_id).status_code == 200
    assert storage_id not in ids_of(get(client, "/reports/storage_choices"), "id")


# --- Retired items keep their history (REQ-26) -------------------------------

def test_retired_item_detail_still_opens_with_history(client, fresh_db):
    before = get(client, "/reports/items/1").get_json()
    assert before["retired"] is None
    assert retire(client, "items", 1).status_code == 200
    after = get(client, "/reports/items/1")
    assert after.status_code == 200
    item = after.get_json()
    assert item["retired"] and len(item["retired"]) == 10  # YYYY-MM-DD
    assert item["movement_history"] == before["movement_history"]


def test_retired_item_still_hidden_from_someone_else(client, fresh_db):
    stranger = add_person(fresh_db)
    assert retire(client, "items", 1).status_code == 200
    assert get(client, "/reports/items/1", stranger).status_code == 404


def test_retired_item_history_rows_are_never_deleted(client, fresh_db):
    rows_before = one_value(fresh_db, "SELECT COUNT(*) FROM item_movement WHERE item_id = 1")
    assert retire(client, "items", 1).status_code == 200
    assert one_value(fresh_db, "SELECT COUNT(*) FROM item_movement WHERE item_id = 1") == rows_before
