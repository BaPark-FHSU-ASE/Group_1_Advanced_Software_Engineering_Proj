# retire will keep row and history. It will now add a retired timestamp. A record can only be retired once nothing is active inside of it. 
# Generaly, this will mean retiring items, storage unit, then room, then building. All must be done before retiring a business'
from app.db.connection import get_connection

RETIRED = "retired"
ALREADY_RETIRED = "already_retired"
NOT_FOUND = "not_found"
NOT_EMPTY = "not_empty"

# kind -> (table, id column)
_TABLES = {
    "business": ("business", "business_id"),
    "building": ("building", "building_id"),
    "room": ("room", "room_id"),
    "storage": ("storage", "storage_id"),
    "item": ("item", "item_id"),
}


_INSIDE = {
    "business": {
        "buildings": (
            "SELECT COUNT(*) FROM building WHERE business_id = ? AND retired IS NULL"
        ),
        "rooms": (
            "SELECT COUNT(*) FROM room r "
            "JOIN building b ON b.building_id = r.building_id "
            "WHERE b.business_id = ? AND r.retired IS NULL"
        ),
        "storage_units": (
            "SELECT COUNT(*) FROM storage s "
            "JOIN room r ON r.room_id = s.room_id "
            "JOIN building b ON b.building_id = r.building_id "
            "WHERE b.business_id = ? AND s.retired IS NULL"
        ),
        "items": (
            "SELECT COUNT(*) FROM item i "
            "JOIN storage s ON s.storage_id = i.storage_id "
            "JOIN room r ON r.room_id = s.room_id "
            "JOIN building b ON b.building_id = r.building_id "
            "WHERE b.business_id = ? AND i.retired IS NULL"
        ),
    },
    "building": {
        "rooms": "SELECT COUNT(*) FROM room WHERE building_id = ? AND retired IS NULL",
        "storage_units": (
            "SELECT COUNT(*) FROM storage s "
            "JOIN room r ON r.room_id = s.room_id "
            "WHERE r.building_id = ? AND s.retired IS NULL"
        ),
        "items": (
            "SELECT COUNT(*) FROM item i "
            "JOIN storage s ON s.storage_id = i.storage_id "
            "JOIN room r ON r.room_id = s.room_id "
            "WHERE r.building_id = ? AND i.retired IS NULL"
        ),
    },
    "room": {
        "storage_units": (
            "SELECT COUNT(*) FROM storage WHERE room_id = ? AND retired IS NULL"
        ),
        "items": (
            "SELECT COUNT(*) FROM item i "
            "JOIN storage s ON s.storage_id = i.storage_id "
            "WHERE s.room_id = ? AND i.retired IS NULL"
        ),
    },
    "storage": {
        "items": "SELECT COUNT(*) FROM item WHERE storage_id = ? AND retired IS NULL",
    },
    "item": {},
}


# Rows inside a record, per table, as a WHERE clause with one "?" for the
# record's id. Used to retire everything inside at once (cascade) and to
# bring that same batch back on restore.
_BUILDINGS_IN_BUSINESS = "SELECT building_id FROM building WHERE business_id = ?"
_ROOMS_IN_BUILDING = "SELECT room_id FROM room WHERE building_id = ?"
_STORAGE_IN_ROOM = "SELECT storage_id FROM storage WHERE room_id = ?"


def _rooms_in(sql):
    return f"SELECT room_id FROM room WHERE building_id IN ({sql})"


def _storage_in(sql):
    return f"SELECT storage_id FROM storage WHERE room_id IN ({sql})"


_DESCENDANTS = {
    "business": [
        ("item", f"storage_id IN ({_storage_in(_rooms_in(_BUILDINGS_IN_BUSINESS))})"),
        ("storage", f"room_id IN ({_rooms_in(_BUILDINGS_IN_BUSINESS)})"),
        ("room", f"building_id IN ({_BUILDINGS_IN_BUSINESS})"),
        ("building", "business_id = ?"),
    ],
    "building": [
        ("item", f"storage_id IN ({_storage_in(_ROOMS_IN_BUILDING)})"),
        ("storage", f"room_id IN ({_ROOMS_IN_BUILDING})"),
        ("room", "building_id = ?"),
    ],
    "room": [
        ("item", f"storage_id IN ({_STORAGE_IN_ROOM})"),
        ("storage", "room_id = ?"),
    ],
    "storage": [
        ("item", "storage_id = ?"),
    ],
    "item": [],
}

_COUNT_KEYS = {"building": "buildings", "room": "rooms", "storage": "storage_units", "item": "items"}


# checks what is inside a record prior to retiring
def still_inside(kind, record_id):
 
    queries = _INSIDE[kind]
    conn = get_connection()
    try:
        counts = {
            what: conn.execute(sql, (record_id,)).fetchone()[0]
            for what, sql in queries.items()
        }
    finally:
        conn.close()

    return {what: n for what, n in counts.items() if n > 0}


def retire(kind, record_id, cascade=False):
    """Retire one record. If something active is still inside it, refuse
    (NOT_EMPTY) unless cascade is set, in which case everything inside is
    retired too, in one transaction and with the same timestamp, so a
    restore can bring back exactly that batch."""
    table, id_column = _TABLES[kind]

    conn = get_connection()
    try:
        row = conn.execute(
            f"SELECT retired FROM {table} WHERE {id_column} = ?", (record_id,)
        ).fetchone()
        if row is None:
            return NOT_FOUND, {}
        if row["retired"] is not None:
            return ALREADY_RETIRED, {}
    finally:
        conn.close()

    inside = still_inside(kind, record_id)
    if inside and not cascade:
        return NOT_EMPTY, inside

    conn = get_connection()
    try:
        # Milliseconds, so two separate retires in the same second stay
        # separate batches for restore.
        stamp = conn.execute("SELECT strftime('%Y-%m-%d %H:%M:%f', 'now')").fetchone()[0]
        for child_kind, where in _DESCENDANTS[kind]:
            child_table, _ = _TABLES[child_kind]
            conn.execute(
                f"UPDATE {child_table} SET retired = ? WHERE retired IS NULL AND {where}",
                (stamp, record_id),
            )
        conn.execute(
            f"UPDATE {table} SET retired = ? WHERE {id_column} = ? AND retired IS NULL",
            (stamp, record_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return RETIRED, inside

def is_retired(kind, record_id):
   
    table, id_column = _TABLES[kind]
    conn = get_connection()
    try:
        row = conn.execute(
            f"SELECT retired FROM {table} WHERE {id_column} = ?", (record_id,)
        ).fetchone()
    finally:
        conn.close()

    if row is None:
        return None
    return row["retired"] is not None

# --- Restore (undo a retire) -------------------------------------------------
# Clears the retired timestamp. A record can only come back while the thing
# it sits in is active, so a room can't be restored into a retired building.

RESTORED = "restored"
NOT_RETIRED = "not_retired"
PARENT_RETIRED = "parent_retired"

# kind -> (parent kind, SQL for the parent's id)
_PARENT = {
    "building": ("business", "SELECT business_id FROM building WHERE building_id = ?"),
    "room": ("building", "SELECT building_id FROM room WHERE room_id = ?"),
    "storage": ("room", "SELECT room_id FROM storage WHERE storage_id = ?"),
    "item": ("storage", "SELECT storage_id FROM item WHERE item_id = ?"),
}


def restore(kind, record_id):
    """Returns (outcome, parent kind or None)."""
    table, id_column = _TABLES[kind]
    conn = get_connection()
    try:
        row = conn.execute(
            f"SELECT retired FROM {table} WHERE {id_column} = ?", (record_id,)
        ).fetchone()
        if row is None:
            return NOT_FOUND, None
        if row["retired"] is None:
            return NOT_RETIRED, None

        if kind in _PARENT:
            parent_kind, sql = _PARENT[kind]
            parent_id = conn.execute(sql, (record_id,)).fetchone()[0]
            # An item retired while In Transit has no storage unit to check.
            if parent_id is not None:
                parent_table, parent_column = _TABLES[parent_kind]
                parent = conn.execute(
                    f"SELECT retired FROM {parent_table} WHERE {parent_column} = ?",
                    (parent_id,),
                ).fetchone()
                if parent["retired"] is not None:
                    return PARENT_RETIRED, parent_kind

        # Bring back whatever was retired along with it (same timestamp);
        # anything retired on its own, earlier or later, stays retired.
        stamp = row["retired"]
        for child_kind, where in _DESCENDANTS[kind]:
            child_table, _ = _TABLES[child_kind]
            conn.execute(
                f"UPDATE {child_table} SET retired = NULL WHERE retired = ? AND {where}",
                (stamp, record_id),
            )
        conn.execute(
            f"UPDATE {table} SET retired = NULL WHERE {id_column} = ?", (record_id,)
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return RESTORED, None
