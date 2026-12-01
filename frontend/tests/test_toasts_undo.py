"""Toast messages and their Undo button, against a fake API."""

from tests import sample_data
from tests.conftest import page_text


def _undo(client):
    with client.session_transaction() as sess:
        return sess.get("_undo")


# --- Toasts --------------------------------------------------------------------

def test_success_message_shows_as_a_toast(client, api):
    client.post("/items/1/status", data={"status": "In Use"})
    html = client.get("/items/1").get_data(as_text=True)
    assert 'class="toast toast-success"' in html and "Marked as In Use." in html
    assert 'role="status"' in html


def test_error_message_shows_as_an_alert_toast_without_undo(client, api):
    api.fail("retire_room", 409, "Can't retire this room: 2 items still inside")
    client.post("/rooms/1/retire", data={"building_id": 1},
                headers={"Referer": "http://localhost/building/1"})
    html = client.get("/building/1").get_data(as_text=True)
    assert 'class="toast toast-error"' in html and 'role="alert"' in html
    assert "toast-action" not in html


def test_no_toast_region_without_messages(client, api):
    assert "toast-region" not in client.get("/items").get_data(as_text=True)


# --- Undo retire -----------------------------------------------------------------

def test_retiring_an_item_offers_undo(client, api):
    client.post("/items/1/retire")
    assert _undo(client)["action"] == "/items/1/restore"
    html = client.get("/items").get_data(as_text=True)
    assert 'action="/items/1/restore"' in html and ">Undo</button>" in html


def test_undo_is_shown_once(client, api):
    client.post("/items/1/retire")
    client.get("/items")
    assert _undo(client) is None
    assert "toast-action" not in client.get("/items").get_data(as_text=True)


def test_restore_item(client, api):
    resp = client.post("/items/1/restore")
    assert api.called("restore_item") == [(1, 1)]
    assert resp.location.endswith("/items/1")
    assert "Restored the item." in page_text(client.get("/items/1"))


def test_restore_blocked_shows_the_apis_reason(client, api):
    api.fail("restore_room", 409, "Can't restore this room: its building is retired. Restore the building first.")
    client.post("/rooms/3/restore", data={"building_id": 1},
                headers={"Referer": "http://localhost/building/1"})
    assert "Restore the building first." in page_text(client.get("/building/1"))


def test_retiring_a_room_undo_keeps_the_building(client, api):
    client.post("/rooms/3/retire", data={"building_id": 1})
    undo = _undo(client)
    assert undo["action"] == "/rooms/3/restore" and undo["fields"] == {"building_id": 1}
    resp = client.post("/rooms/3/restore", data={"building_id": 1})
    assert api.called("restore_room") == [(1, 3)]
    assert resp.location.endswith("/building/1")


def test_retiring_storage_building_and_business_offer_undo(client, api):
    client.post("/storage/2/retire", data={"building_id": 1})
    assert _undo(client)["action"] == "/storage/2/restore"
    client.post("/building/2/retire")
    assert _undo(client)["action"] == "/building/2/restore"
    client.post("/businesses/1/retire")
    assert _undo(client)["action"] == "/businesses/1/restore"


def test_restore_storage_building_and_business(client, api):
    assert client.post("/storage/2/restore").location.endswith("/storage/2")
    assert client.post("/building/2/restore").location.endswith("/building/2")
    assert client.post("/businesses/1/restore").location.endswith("/dashboard")
    assert api.called("restore_storage") == [(1, 2)]
    assert api.called("restore_building") == [(1, 2)]
    assert api.called("restore_business") == [(1, 1)]


# --- Undo status change ------------------------------------------------------------

def test_status_change_offers_undo_back_to_the_old_status(client, api):
    client.post("/items/1/status", data={"status": "In Transit"})
    undo = _undo(client)
    assert undo["action"] == "/items/1/status"
    assert undo["fields"] == {"status": "In Storage", "storage_id": 1}
    html = client.get("/items/1").get_data(as_text=True)
    assert 'name="status" value="In Storage"' in html


def test_undo_from_in_transit_leaves_out_storage(client, api):
    api.returns["get_item_detail"] = sample_data.item_detail(status="In Transit")
    client.post("/items/1/status", data={"status": "In Storage", "storage_id": 1})
    assert _undo(client)["fields"] == {"status": "In Transit"}


def test_unchanged_status_offers_no_undo(client, api):
    api.returns["change_item_status"] = False
    client.post("/items/1/status", data={"status": "In Storage"})
    assert _undo(client) is None


def test_undo_goes_through_the_status_endpoint(client, api):
    # Clicking Undo is just another status change, so it's logged too (NF-REQ-5).
    client.post("/items/1/status", data={"status": "In Storage", "storage_id": 1})
    assert api.called("change_item_status")[-1] == (1, 1, "In Storage", 1)
    assert api.called("update_item") == []


# --- Retire everything inside (cascade) ------------------------------------------

def test_empty_record_gets_the_plain_retire_button(client, api):
    api.returns["get_storage_report"] = {**sample_data.storage_report(), "items": []}
    text = page_text(client.get("/storage/1"))
    assert "Yes, retire this storage unit" in text
    assert "everything inside" not in text


def test_cascade_button_sends_cascade(client, api):
    api.returns["retire_room"] = {"room_id": 1, "retired_inside": {"storage_units": 2, "items": 3}}
    client.post("/rooms/1/retire", data={"building_id": 1, "cascade": "1"})
    assert api.called("retire_room") == [(1, 1, True)]
    text = page_text(client.get("/building/1"))
    assert "Retired the room and the 2 storage units and 3 items inside it." in text


def test_cascade_retire_still_offers_undo(client, api):
    api.returns["retire_building"] = {"building_id": 1, "retired_inside": {"rooms": 1, "items": 3}}
    client.post("/building/1/retire", data={"cascade": "1"})
    assert api.called("retire_building") == [(1, 1, True)]
    assert _undo(client)["action"] == "/building/1/restore"


def test_cascade_business_message(client, api):
    api.returns["retire_business"] = {"business_id": 1, "name": "Prairie Roofing",
                                      "retired_inside": {"buildings": 2, "items": 3}}
    client.post("/businesses/1/retire", data={"cascade": "1"})
    assert api.called("retire_business") == [(1, 1, True)]
    text = page_text(client.get("/dashboard"))
    assert 'Retired "Prairie Roofing" and the 2 buildings and 3 items inside it.' in text
