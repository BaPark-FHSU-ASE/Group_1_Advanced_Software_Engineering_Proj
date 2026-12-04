"""Retiring several items at once from the Items page, against a fake API."""

import api_client
from tests.conftest import page_text


def _flashes(client):
    with client.session_transaction() as sess:
        return sess.get("_flashes", [])


def _undo(client):
    with client.session_transaction() as sess:
        return sess.get("_undo")


# --- The page -------------------------------------------------------------------

def test_owner_sees_checkboxes_and_bulk_bar(client, api):
    html = client.get("/items").get_data(as_text=True)
    assert 'id="bulk-retire"' in html and "Retire selected" in html
    assert 'name="item_ids" value="1"' in html and "data-bulk-all" in html


def test_employee_sees_no_bulk_retire(employee, api):
    html = employee.get("/items").get_data(as_text=True)
    assert "bulk-retire" not in html and 'name="item_ids"' not in html


def test_no_bulk_bar_when_there_are_no_items(client, api):
    api.returns["get_items"] = []
    assert "bulk-retire" not in client.get("/items").get_data(as_text=True)


# --- Retiring -------------------------------------------------------------------

def test_bulk_retire_retires_each_ticked_item(client, api):
    resp = client.post("/items/retire", data={"item_ids": ["1", "2", "2"]})
    assert api.called("retire_item") == [(1, 1), (1, 2)]
    assert resp.location.endswith("/items")
    assert _flashes(client) == [("success", "Retired 2 items. Their history is kept.")]


def test_bulk_retire_offers_undo_for_all_of_them(client, api):
    client.post("/items/retire", data={"item_ids": ["1", "2"]})
    undo = _undo(client)
    assert undo["action"] == "/items/restore" and undo["fields"] == {"item_ids": "1,2"}


def test_bulk_retire_with_nothing_ticked(client, api):
    resp = client.post("/items/retire", data={})
    assert api.called("retire_item") == []
    assert resp.location.endswith("/items")
    assert _flashes(client) == [("error", "Tick at least one item to retire.")]


def test_one_failure_doesnt_stop_the_rest(client, api):
    def retire(user_id, item_id):
        if item_id == 2:
            raise api_client.ApiError(403, "The owner role is required")
    api.returns["retire_item"] = retire

    client.post("/items/retire", data={"item_ids": ["1", "2", "3"]})
    assert [args[1] for args in api.called("retire_item")] == [1, 2, 3]
    # The error comes first so Undo stays on the success toast
    assert _flashes(client) == [
        ("error", "Couldn't retire 1 item: The owner role is required"),
        ("success", "Retired 2 items. Their history is kept."),
    ]
    assert _undo(client)["fields"] == {"item_ids": "1,3"}


def test_all_failing_offers_no_undo(client, api):
    api.fail("retire_item", 403, "The owner role is required")
    client.post("/items/retire", data={"item_ids": ["1"]})
    assert _flashes(client) == [("error", "Couldn't retire 1 item: The owner role is required")]
    assert _undo(client) is None


# --- Undo -----------------------------------------------------------------------

def test_undo_restores_every_item(client, api):
    resp = client.post("/items/restore", data={"item_ids": "1,3"})
    assert api.called("restore_item") == [(1, 1), (1, 3)]
    assert resp.location.endswith("/items")
    assert "Restored 2 items." in page_text(client.get("/items"))
