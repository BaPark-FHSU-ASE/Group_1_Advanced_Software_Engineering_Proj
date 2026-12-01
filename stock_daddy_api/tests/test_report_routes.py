"""
Tests for GET /reports/compliance and GET /reports/aged-items (REQ-16, REQ-23).
"""

import shutil

import pytest

from app.config import Config
from tests.conftest import _REAL_DB
from tests.route_helpers import *  # noqa: F403  (DALE, JESS, load_app, run_sql, assert_error, ...)

app = load_app("stock_daddy_api_main_report_routes")


@pytest.fixture
def fresh_db(monkeypatch, tmp_path):
    path = tmp_path / "stockdaddy_report_routes.db"
    shutil.copyfile(_REAL_DB, path)
    monkeypatch.setattr(Config, "DB_PATH", str(path))
    return path


@pytest.fixture
def client(fresh_db):
    return app.test_client()


def test_compliance_requires_user_id(client):
    assert_error(client.get("/reports/compliance"), 400, "user_id is required")


def test_compliance_returns_known_seed_values(client):
    rows = client.get("/reports/compliance", query_string={"user_id": DALE}).get_json()
    nail_gun = next(r for r in rows if r["building_id"] == 1 and r["item_type"] == "Nail Gun")
    assert nail_gun["target"] == 3 and nail_gun["on_hand"] == 7 and nail_gun["available"] == 3


def test_compliance_works_for_an_employee_too(client):
    # read-only report, employee role is enough (unlike POST /plans)
    rows = client.get("/reports/compliance", query_string={"user_id": JESS}).get_json()
    assert len(rows) > 0


def test_compliance_empty_for_a_stranger(client, fresh_db):
    stranger = add_person(fresh_db)
    rows = client.get("/reports/compliance", query_string={"user_id": stranger}).get_json()
    assert rows == []


def test_aged_items_requires_user_id(client):
    assert_error(client.get("/reports/aged-items"), 400, "user_id is required")


def test_aged_items_flags_an_aged_nail_gun(client, fresh_db):
    item_id = run_sql(
        fresh_db,
        "INSERT INTO item (item_type_id, storage_id, item_name, item_status, date_added) "
        "VALUES (1, 1, 'Old Nail Gun', 'In Storage', datetime('now', '-800 days'))",
    )
    rows = client.get("/reports/aged-items", query_string={"user_id": DALE}).get_json()
    assert any(r["item_id"] == item_id for r in rows)


def test_aged_items_works_for_an_employee_too(client, fresh_db):
    run_sql(
        fresh_db,
        "INSERT INTO item (item_type_id, storage_id, item_name, item_status, date_added) "
        "VALUES (1, 1, 'Old Nail Gun', 'In Storage', datetime('now', '-800 days'))",
    )
    rows = client.get("/reports/aged-items", query_string={"user_id": JESS}).get_json()
    assert any(r["name"] == "Old Nail Gun" for r in rows)
