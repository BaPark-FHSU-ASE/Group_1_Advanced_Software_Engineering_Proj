from flask import jsonify
from app.Validation_Helper import ValidationError, parse_body
from app.access import require_record_role
from app.repositories import retire_repository

_INSIDE_WORDS = [
    ("buildings", "building", "buildings"),
    ("rooms", "room", "rooms"),
    ("storage_units", "storage unit", "storage units"),
    ("items", "item", "items"),
]


def describe_inside(inside):
    """{"storage_units": 2, "items": 21} -> "2 storage units and 21 items"."""
    parts = []
    for key, one, many in _INSIDE_WORDS:
        count = inside.get(key, 0)
        if count:
            parts.append(f"{count} {one if count == 1 else many}")
    if len(parts) > 1:
        return ", ".join(parts[:-1]) + " and " + parts[-1]
    return "".join(parts)


def retire_record(kind, record_id, repository):
    """Body: user_id, and optionally cascade: true to retire everything
    inside too. Without cascade, anything still inside is a 409 (NF-REQ-13)."""
    data = parse_body(required={"user_id": int}, optional={"cascade": bool})
    require_record_role(kind, record_id, data["user_id"], "owner")
    outcome, inside = retire_repository.retire(kind, record_id, data.get("cascade", False))
    if outcome == retire_repository.NOT_EMPTY:
        message = f"Can't retire this {kind}: {describe_inside(inside)} still inside"
        return jsonify({"error": message, "still_inside": inside}), 409

    result = repository.get_by_id(record_id).to_dict()
    # What came along with it, e.g. {"storage_units": 2, "items": 21}
    result["retired_inside"] = inside
    return jsonify(result)


def restore_record(kind, record_id, repository):
    """Undo a retire (owner only). 409 if it isn't retired, or if what it
    sits in is still retired (restore that first)."""
    data = parse_body(required={"user_id": int})
    require_record_role(kind, record_id, data["user_id"], "owner")
    outcome, parent_kind = retire_repository.restore(kind, record_id)
    word = _PARENT_WORDS.get(kind, kind)
    if outcome == retire_repository.NOT_RETIRED:
        raise ValidationError(f"That {word} isn't retired", 409)
    if outcome == retire_repository.PARENT_RETIRED:
        parent = _PARENT_WORDS[parent_kind]
        raise ValidationError(
            f"Can't restore this {word}: its {parent} is retired. Restore the {parent} first.", 409)
    return jsonify(repository.get_by_id(record_id).to_dict())



_PARENT_WORDS = {
    "business": "business",
    "building": "building",
    "room": "room",
    "storage": "storage unit",
}


def require_not_retired(kind, record_id):
    if retire_repository.is_retired(kind, record_id):
        raise ValidationError(f"That {_PARENT_WORDS[kind]} is retired", 409)