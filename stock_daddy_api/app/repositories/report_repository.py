"""
All the SQL for the read-only reports: compliance and aged items (REQ-16,
REQ-23), plus the page reports the frontend reads (see the section below).

Both reports cover every active business the caller belongs to, owner or
employee, not just businesses they own (unlike POST /plans, which is
owner-only). A report is read-only, so there's nothing an employee could
break by viewing one.
"""

from app.db.connection import get_connection

# An item's last known storage unit: where it is now, or, while it's In
# Transit (storage_id is NULL), where its most recent movement left from.
# Without this, an In Transit item past its service life would silently
# vanish from the aged-items report instead of being flagged.
_ITEM_LAST_STORAGE_SQL = (
    "COALESCE(i.storage_id, ("
    "  SELECT COALESCE(m.to_storage_id, m.from_storage_id) FROM item_movement m "
    "  WHERE m.item_id = i.item_id "
    "    AND (m.to_storage_id IS NOT NULL OR m.from_storage_id IS NOT NULL) "
    "  ORDER BY m.moved_at DESC, m.item_movement_id DESC LIMIT 1"
    "))"
)


def member_business_ids(user_id):
    """Active businesses where user_id has any role, lowest id first."""
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT b.business_id FROM business b "
            "JOIN business_member m ON m.business_id = b.business_id "
            "WHERE m.owner_id = ? AND b.retired IS NULL "
            "ORDER BY b.business_id",
            (user_id,),
        ).fetchall()
    finally:
        conn.close()
    return [row["business_id"] for row in rows]


def get_compliance(business_ids):
    """Surplus/shortage per building/item type (REQ-16).

    Reads straight from v_building_item_type_position, which already
    excludes retired items, storage, rooms, and buildings. Retired
    businesses are excluded here since the view has no business_id column
    of its own.
    """
    if not business_ids:
        return []

    marks = ",".join("?" * len(business_ids))
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT bl.business_id, bl.building_id, bl.city, bl.street_address, "
            "       it.item_type_id, it.name AS item_type, "
            "       p.target_qty, p.present_qty, p.available_qty, "
            "       (p.present_qty - p.target_qty) AS variance "
            "FROM v_building_item_type_position p "
            "JOIN building bl ON bl.building_id = p.building_id "
            "JOIN item_type it ON it.item_type_id = p.item_type_id "
            f"WHERE bl.business_id IN ({marks}) AND bl.retired IS NULL "
            "ORDER BY bl.business_id, bl.building_id, it.name",
            business_ids,
        ).fetchall()
    finally:
        conn.close()

    return [
        {
            "business_id": row["business_id"],
            "building_id": row["building_id"],
            "building": row["city"],
            "item_type_id": row["item_type_id"],
            "item_type": row["item_type"],
            "target": row["target_qty"],
            "on_hand": row["present_qty"],
            "available": row["available_qty"],
            "variance": row["variance"],
        }
        for row in rows
    ]


def get_aged_items(business_ids):
    """Items past their item type's configured service life (REQ-23).

    An item is flagged when its age (today - date_added) exceeds
    item_type.service_life_days. Item types with service_life_days = NULL
    have no limit configured, so their items are never flagged. Retired
    items, storage, rooms, and buildings are excluded, same convention as
    the compliance view.
    """
    if not business_ids:
        return []

    marks = ",".join("?" * len(business_ids))
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT bl.business_id, i.item_id, i.item_name, it.name AS item_type, "
            "       i.item_status, i.date_added, it.service_life_days, "
            "       CAST(julianday('now') - julianday(i.date_added) AS INTEGER) AS age_days "
            "FROM item i "
            "JOIN item_type it ON it.item_type_id = i.item_type_id "
            f"JOIN storage s ON s.storage_id = {_ITEM_LAST_STORAGE_SQL} "
            "JOIN room r ON r.room_id = s.room_id "
            "JOIN building bl ON bl.building_id = r.building_id "
            f"WHERE bl.business_id IN ({marks}) "
            "  AND it.service_life_days IS NOT NULL "
            "  AND i.retired IS NULL AND s.retired IS NULL "
            "  AND r.retired IS NULL AND bl.retired IS NULL "
            "  AND julianday('now') - julianday(i.date_added) > it.service_life_days "
            "ORDER BY age_days DESC",
            business_ids,
        ).fetchall()
    finally:
        conn.close()

    return [
        {
            "business_id": row["business_id"],
            "item_id": row["item_id"],
            "name": row["item_name"],
            "type": row["item_type"],
            "status": row["item_status"],
            "age_days": row["age_days"],
            "service_life_days": row["service_life_days"],
            "days_over": row["age_days"] - row["service_life_days"],
        }
        for row in rows
    ]


# ---------------------------------------------------------------------------
# Page reports for the frontend (API_CONTRACT.md, "Reports").
#
# Same rules as the two reports above: the caller sees every active
# business they're a member of, retired records are left out, and a record
# that doesn't exist or isn't theirs comes back as None so the controller
# can answer 404 either way (NF-REQ-12).
# ---------------------------------------------------------------------------

NO_PLACE = "—"

# True (1) when an item is older than its type's service life (REQ-23).
_EXPIRED_SQL = (
    "(it.service_life_days IS NOT NULL "
    " AND julianday('now') - julianday(i.date_added) > it.service_life_days)"
)
_DAYS_OVER_SQL = (
    "CAST(julianday('now') - julianday(i.date_added) AS INTEGER) - it.service_life_days"
)


def member_roles(user_id):
    """{business_id: role} for every active business user_id belongs to."""
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT b.business_id, m.role FROM business b "
            "JOIN business_member m ON m.business_id = b.business_id "
            "WHERE m.owner_id = ? AND b.retired IS NULL "
            "ORDER BY b.business_id",
            (user_id,),
        ).fetchall()
    finally:
        conn.close()
    return {row["business_id"]: row["role"] for row in rows}


def _marks(ids):
    return ",".join("?" * len(ids))


def _building_name(row):
    return f'{row["city"]} — {row["street_address"]}'


def _building_address(row):
    return f'{row["street_address"]}, {row["city"]}, {row["state"]}'


def _storages_by_room(conn, building_ids):
    """Active storage units in these buildings, grouped by room, each with a
    count of the active items inside it."""
    if not building_ids:
        return {}
    rows = conn.execute(
        "SELECT s.storage_id, s.room_id, s.storage_type, "
        "       (SELECT COUNT(*) FROM item i "
        "        WHERE i.storage_id = s.storage_id AND i.retired IS NULL) AS item_count "
        "FROM storage s "
        "JOIN room r ON r.room_id = s.room_id "
        f"WHERE r.building_id IN ({_marks(building_ids)}) "
        "  AND s.retired IS NULL AND r.retired IS NULL "
        "ORDER BY s.storage_id",
        building_ids,
    ).fetchall()
    grouped = {}
    for row in rows:
        grouped.setdefault(row["room_id"], []).append({
            "id": row["storage_id"],
            "name": row["storage_type"],  # storage has no separate name column
            "type": row["storage_type"],
            "item_count": row["item_count"],
        })
    return grouped


def _rooms_by_building(conn, building_ids):
    if not building_ids:
        return {}
    storages = _storages_by_room(conn, building_ids)
    rows = conn.execute(
        "SELECT room_id, building_id, location FROM room "
        f"WHERE building_id IN ({_marks(building_ids)}) AND retired IS NULL "
        "ORDER BY room_id",
        building_ids,
    ).fetchall()
    grouped = {}
    for row in rows:
        grouped.setdefault(row["building_id"], []).append({
            "id": row["room_id"],
            "name": row["location"],
            "storages": storages.get(row["room_id"], []),
        })
    return grouped


def get_dashboard(roles):
    """Business -> Building -> Room -> Storage for the Dashboard (REQ-8)."""
    business_ids = list(roles)
    if not business_ids:
        return []

    conn = get_connection()
    try:
        businesses = conn.execute(
            "SELECT business_id, name FROM business "
            f"WHERE business_id IN ({_marks(business_ids)}) ORDER BY business_id",
            business_ids,
        ).fetchall()
        buildings = conn.execute(
            "SELECT building_id, business_id, street_address, city, state FROM building "
            f"WHERE business_id IN ({_marks(business_ids)}) AND retired IS NULL "
            "ORDER BY building_id",
            business_ids,
        ).fetchall()
        building_ids = [b["building_id"] for b in buildings]
        rooms = _rooms_by_building(conn, building_ids)
        shortages = {}
        if building_ids:
            shortages = dict(conn.execute(
                "SELECT building_id, COUNT(*) FROM v_building_item_type_position "
                f"WHERE building_id IN ({_marks(building_ids)}) AND shortage_qty > 0 "
                "GROUP BY building_id",
                building_ids,
            ).fetchall())
    finally:
        conn.close()

    by_business = {}
    for b in buildings:
        b_rooms = rooms.get(b["building_id"], [])
        b_storages = [s for r in b_rooms for s in r["storages"]]
        by_business.setdefault(b["business_id"], []).append({
            "id": b["building_id"],
            "name": _building_name(b),
            "address": _building_address(b),
            "street_address": b["street_address"],
            "city": b["city"],
            "state": b["state"],
            "room_count": len(b_rooms),
            "storage_count": len(b_storages),
            "item_count": sum(s["item_count"] for s in b_storages),
            "shortage_count": shortages.get(b["building_id"], 0),
            "rooms": b_rooms,
        })

    return [
        {
            "id": biz["business_id"],
            "name": biz["name"],
            "role": roles[biz["business_id"]],
            "buildings": by_business.get(biz["business_id"], []),
        }
        for biz in businesses
    ]


def get_building(roles, building_id):
    """One building's rooms, storage, and compliance table (UI-REQ-1, UI-REQ-3)."""
    business_ids = list(roles)
    if not business_ids:
        return None

    conn = get_connection()
    try:
        b = conn.execute(
            "SELECT building_id, business_id, street_address, city, state FROM building "
            f"WHERE building_id = ? AND retired IS NULL AND business_id IN ({_marks(business_ids)})",
            [building_id, *business_ids],
        ).fetchone()
        if b is None:
            return None
        rooms = _rooms_by_building(conn, [building_id]).get(building_id, [])
        compliance = conn.execute(
            "SELECT it.item_type_id, it.name AS item_type, p.target_qty, "
            "       p.present_qty, p.available_qty, "
            "       (p.present_qty - p.target_qty) AS variance "
            "FROM v_building_item_type_position p "
            "JOIN item_type it ON it.item_type_id = p.item_type_id "
            "WHERE p.building_id = ? ORDER BY it.name",
            (building_id,),
        ).fetchall()
    finally:
        conn.close()

    return {
        "id": b["building_id"],
        "name": _building_name(b),
        "address": _building_address(b),
        "street_address": b["street_address"],
        "city": b["city"],
        "state": b["state"],
        "business_id": b["business_id"],
        "role": roles[b["business_id"]],
        "rooms": rooms,
        "compliance": [
            {
                "item_type_id": row["item_type_id"],
                "item_type": row["item_type"],
                "target": row["target_qty"],
                "on_hand": row["present_qty"],
                "available": row["available_qty"],
                "variance": row["variance"],
            }
            for row in compliance
        ],
    }


def get_storage(roles, storage_id):
    """One storage unit and the items in it (UI-REQ-2)."""
    business_ids = list(roles)
    if not business_ids:
        return None

    conn = get_connection()
    try:
        s = conn.execute(
            "SELECT s.storage_id, s.storage_type, r.room_id, r.location, "
            "       bl.building_id, bl.business_id, bl.street_address, bl.city "
            "FROM storage s "
            "JOIN room r ON r.room_id = s.room_id "
            "JOIN building bl ON bl.building_id = r.building_id "
            "WHERE s.storage_id = ? "
            "  AND s.retired IS NULL AND r.retired IS NULL AND bl.retired IS NULL "
            f"  AND bl.business_id IN ({_marks(business_ids)})",
            [storage_id, *business_ids],
        ).fetchone()
        if s is None:
            return None
        items = conn.execute(
            "SELECT i.item_id, i.item_name, it.name AS item_type, i.item_status, "
            f"       {_EXPIRED_SQL} AS expired "
            "FROM item i JOIN item_type it ON it.item_type_id = i.item_type_id "
            "WHERE i.storage_id = ? AND i.retired IS NULL ORDER BY i.item_id",
            (storage_id,),
        ).fetchall()
    finally:
        conn.close()

    return {
        "id": s["storage_id"],
        "type": s["storage_type"],
        "role": roles[s["business_id"]],
        "room": {"id": s["room_id"], "name": s["location"]},
        "building": {"id": s["building_id"], "name": _building_name(s)},
        "items": [
            {
                "id": row["item_id"],
                "name": row["item_name"],
                "type": row["item_type"],
                "status": row["item_status"],
                "expired": bool(row["expired"]),
            }
            for row in items
        ],
    }


# The columns the item list and item detail share. An item In Transit has no
# storage_id, so its current building/room/storage come back NULL; ownership
# is traced through its last known storage instead (owner joins below).
_ITEM_SELECT = (
    "SELECT i.item_id, i.item_name, i.item_type_id, it.name AS item_type, "
    "       i.item_status, i.storage_id, i.date_added, i.retired, "
    "       b.city AS building, r.location AS room, s.storage_type AS storage, "
    "       obl.business_id, "
    f"      {_EXPIRED_SQL} AS expired, {_DAYS_OVER_SQL} AS days_over "
    "FROM item i "
    "JOIN item_type it ON it.item_type_id = i.item_type_id "
    "LEFT JOIN storage s ON s.storage_id = i.storage_id "
    "LEFT JOIN room r ON r.room_id = s.room_id "
    "LEFT JOIN building b ON b.building_id = r.building_id "
    f"JOIN storage os ON os.storage_id = {_ITEM_LAST_STORAGE_SQL} "
    "JOIN room ort ON ort.room_id = os.room_id "
    "JOIN building obl ON obl.building_id = ort.building_id "
)


def _item_row(row):
    return {
        "id": row["item_id"],
        "name": row["item_name"],
        "type": row["item_type"],
        "status": row["item_status"],
        "building": row["building"] or "In transit",
        "room": row["room"] or NO_PLACE,
        "storage": row["storage"] or NO_PLACE,
        "expired": bool(row["expired"]),
    }


def get_items(roles):
    """Every active item the user can see, with its location (REQ-6, REQ-23)."""
    business_ids = list(roles)
    if not business_ids:
        return []

    conn = get_connection()
    try:
        rows = conn.execute(
            _ITEM_SELECT
            + f"WHERE obl.business_id IN ({_marks(business_ids)}) "
            "  AND i.retired IS NULL ORDER BY i.item_id",
            business_ids,
        ).fetchall()
    finally:
        conn.close()
    return [_item_row(row) for row in rows]


def get_item(roles, item_id):
    """One item with its movement history, newest first (UI-REQ-5).

    Retired items still open (with `retired` set to the date) so their
    history stays readable; nothing else about them can change.
    """
    business_ids = list(roles)
    if not business_ids:
        return None

    conn = get_connection()
    try:
        row = conn.execute(
            _ITEM_SELECT
            # A retired item still opens, so its history can be read (REQ-26).
            + f"WHERE i.item_id = ? AND obl.business_id IN ({_marks(business_ids)})",
            [item_id, *business_ids],
        ).fetchone()
        if row is None:
            return None
        history = conn.execute(
            "SELECT m.moved_at, m.from_status, m.to_status, "
            "       (fb.city || ' / ' || fr.location || ' / ' || fs.storage_type) AS from_place, "
            "       (tb.city || ' / ' || tr.location || ' / ' || ts.storage_type) AS to_place "
            "FROM item_movement m "
            "LEFT JOIN storage fs ON fs.storage_id = m.from_storage_id "
            "LEFT JOIN room fr ON fr.room_id = fs.room_id "
            "LEFT JOIN building fb ON fb.building_id = fr.building_id "
            "LEFT JOIN storage ts ON ts.storage_id = m.to_storage_id "
            "LEFT JOIN room tr ON tr.room_id = ts.room_id "
            "LEFT JOIN building tb ON tb.building_id = tr.building_id "
            "WHERE m.item_id = ? "
            "ORDER BY m.moved_at DESC, m.item_movement_id DESC",
            (item_id,),
        ).fetchall()
    finally:
        conn.close()

    item = _item_row(row)
    expired = item["expired"]
    item.update({
        "item_type_id": row["item_type_id"],
        "storage_id": row["storage_id"],
        "date_added": (row["date_added"] or NO_PLACE)[:10],
        "retired": row["retired"][:10] if row["retired"] else None,
        "role": roles[row["business_id"]],
        "days_over": row["days_over"] if expired else None,
        "movement_history": [
            {
                "date": (h["moved_at"] or NO_PLACE)[:10],
                "from": h["from_place"] or NO_PLACE,
                "to": h["to_place"] or NO_PLACE,
                "status_change": (
                    f'{h["from_status"] or NO_PLACE} → {h["to_status"]}'
                    if h["to_status"] else None
                ),
            }
            for h in history
        ],
    })
    return item


def get_storage_choices(business_ids):
    """Every active storage unit the user can put items in, for dropdowns."""
    if not business_ids:
        return []

    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT s.storage_id, s.storage_type, r.location AS room, "
            "       bl.city, bl.street_address "
            "FROM storage s "
            "JOIN room r ON r.room_id = s.room_id "
            "JOIN building bl ON bl.building_id = r.building_id "
            f"WHERE bl.business_id IN ({_marks(business_ids)}) "
            "  AND s.retired IS NULL AND r.retired IS NULL AND bl.retired IS NULL "
            "ORDER BY bl.building_id, r.room_id, s.storage_id",
            business_ids,
        ).fetchall()
    finally:
        conn.close()
    return [
        {
            "id": row["storage_id"],
            "building": _building_name(row),
            "label": f'{row["room"]} / {row["storage_type"]}',
        }
        for row in rows
    ]
