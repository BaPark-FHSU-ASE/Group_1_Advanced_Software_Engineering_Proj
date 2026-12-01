"""
Tests for report_repository.py (REQ-16, REQ-23).
"""

import shutil

import pytest

from app.config import Config
from app.repositories import report_repository
from tests.conftest import _REAL_DB
from tests.route_helpers import DALE, JESS, add_person, run_sql


@pytest.fixture
def fresh_db(monkeypatch, tmp_path):
    path = tmp_path / "stockdaddy_report_repo.db"
    shutil.copyfile(_REAL_DB, path)
    monkeypatch.setattr(Config, "DB_PATH", str(path))
    return path


def test_member_business_ids_includes_owners_and_employees(fresh_db):
    # Dale is owner, Jess is employee, both of business 1 (seed data)
    assert report_repository.member_business_ids(DALE) == [1]
    assert report_repository.member_business_ids(JESS) == [1]


def test_member_business_ids_empty_for_a_stranger(fresh_db):
    stranger = add_person(fresh_db)
    assert report_repository.member_business_ids(stranger) == []


def test_compliance_matches_known_seed_values(fresh_db):
    rows = report_repository.get_compliance([1])
    nail_gun = next(
        r for r in rows if r["building_id"] == 1 and r["item_type"] == "Nail Gun"
    )
    # Verified against seed data: Salina North target 3, on hand 7, available 3
    assert nail_gun["target"] == 3
    assert nail_gun["on_hand"] == 7
    assert nail_gun["available"] == 3
    assert nail_gun["variance"] == 4


def test_compliance_empty_for_no_businesses(fresh_db):
    assert report_repository.get_compliance([]) == []


def test_compliance_excludes_retired_building(fresh_db):
    run_sql(fresh_db, "UPDATE building SET retired = datetime('now') WHERE building_id = 1")
    rows = report_repository.get_compliance([1])
    assert all(r["building_id"] != 1 for r in rows)


def test_aged_items_flags_item_past_service_life(fresh_db):
    # item_type 1 = Nail Gun, service_life_days = 730 (seed data)
    item_id = run_sql(
        fresh_db,
        "INSERT INTO item (item_type_id, storage_id, item_name, item_status, date_added) "
        "VALUES (1, 1, 'Old Nail Gun', 'In Storage', datetime('now', '-800 days'))",
    )
    rows = report_repository.get_aged_items([1])
    flagged = next(r for r in rows if r["item_id"] == item_id)
    assert flagged["days_over"] == 70


def test_aged_items_excludes_type_with_no_limit(fresh_db):
    # item_type 2 = Air Compressor, service_life_days = NULL (seed data)
    item_id = run_sql(
        fresh_db,
        "INSERT INTO item (item_type_id, storage_id, item_name, item_status, date_added) "
        "VALUES (2, 1, 'Old Compressor', 'In Storage', datetime('now', '-10000 days'))",
    )
    ids = [r["item_id"] for r in report_repository.get_aged_items([1])]
    assert item_id not in ids


def test_aged_items_includes_in_transit_item_past_its_limit(fresh_db):
    # Air Compressor #99 (seed data) is In Transit, left storage 1. Give its
    # type a service life and age it past that limit, same pattern as
    # frontend/tests/test_expired_items.py - an in-transit item must still
    # be traceable to its business through its last movement, not dropped.
    import sqlite3

    run_sql(fresh_db, "UPDATE item_type SET service_life_days = 30 WHERE item_type_id = 2")
    conn = sqlite3.connect(fresh_db)
    item_id = conn.execute(
        "SELECT item_id FROM item WHERE item_name = 'Air Compressor #99'"
    ).fetchone()[0]
    conn.execute(
        "UPDATE item SET date_added = datetime('now', '-60 days') WHERE item_id = ?",
        (item_id,),
    )
    conn.commit()
    conn.close()

    ids = [r["item_id"] for r in report_repository.get_aged_items([1])]
    assert item_id in ids
