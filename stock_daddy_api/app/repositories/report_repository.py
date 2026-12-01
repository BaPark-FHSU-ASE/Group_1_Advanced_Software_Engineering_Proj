"""
All the SQL for the two read-only reports (REQ-16, REQ-23).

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
