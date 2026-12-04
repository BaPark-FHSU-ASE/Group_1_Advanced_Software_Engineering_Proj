"""The item list, adding items, and an item's own page (Layer 1: Custody)."""

from flask import Blueprint, Response, flash, redirect, render_template, request, url_for

import api_client
from helpers import current_user_id, form_int, form_text, login_required, offer_undo

bp = Blueprint("items", __name__)


@bp.route("/items")
@login_required
def items():
    item_list = api_client.get_items(current_user_id())
    expired_count = sum(1 for item in item_list if item.get("expired"))
    return render_template("items.html", items=item_list, expired_count=expired_count)


@bp.route("/items/new", methods=["GET", "POST"])
@login_required
def new_items():
    """Add one item, or several of one type at once (REQ-6, REQ-14)."""
    user_id = current_user_id()
    error = None
    form = {
        "storage_id": request.values.get("storage_id", type=int),
        "item_type_id": form_int("item_type_id"),
        "quantity": request.form.get("quantity", 1, type=int),
        "name": form_text("name"),
    }

    if request.method == "POST":
        try:
            new_ids = api_client.add_items(user_id, form["storage_id"], form["item_type_id"],
                                           form["quantity"], form["name"])
        except api_client.ApiError as e:
            # Stay on the form so nothing typed is lost. 404 means the
            # storage unit or type isn't one of theirs.
            error = ("That storage unit or item type wasn't found."
                     if e.status == 404 else e.message)
        else:
            flash(f"Added {len(new_ids)} item{'s' if len(new_ids) != 1 else ''}.", "success")
            if len(new_ids) == 1:
                return redirect(url_for("items.item_detail", item_id=new_ids[0]))
            return redirect(url_for("items.items"))

    return render_template(
        "item_form.html",
        item_types=api_client.get_item_types(user_id),
        storages=api_client.get_storage_choices(user_id),
        form=form,
        max_qty=api_client.MAX_ITEMS_PER_ADD,
        error=error,
    )


@bp.route("/items/<int:item_id>")
@login_required
def item_detail(item_id):
    user_id = current_user_id()
    item = api_client.get_item_detail(user_id, item_id)
    is_item_owner = item.get("role") == "owner"
    # An In Transit item needs somewhere to arrive, so offer the user's
    # storage units alongside the status buttons.
    storages = (api_client.get_storage_choices(user_id)
                if item["status"] == "In Transit" and not item.get("retired") else [])
    return render_template(
        "item_detail.html",
        item=item,
        statuses=api_client.ITEM_STATUSES,
        storages=storages,
        is_item_owner=is_item_owner,
        item_types=api_client.get_item_types(user_id) if is_item_owner else [],
    )


@bp.route("/items/<int:item_id>/status", methods=["POST"])
@login_required
def item_status(item_id):
    """Change status (REQ-11). The API writes the item and its movement
    record in one transaction (REQ-12), so history can't be skipped."""
    user_id = current_user_id()
    new_status = request.form.get("status", "")
    before = api_client.get_item_detail(user_id, item_id)
    changed = api_client.change_item_status(user_id, item_id, new_status,
                                            form_int("storage_id"))
    if changed:
        flash(f"Marked as {new_status}.", "success")
        # Undo sets the old status back through the same endpoint, so it's
        # logged as one more movement; history is never rewritten (NF-REQ-5).
        offer_undo("items.item_status", item_id=item_id,
                   fields={"status": before["status"], "storage_id": before["storage_id"]})
    return redirect(url_for("items.item_detail", item_id=item_id))


@bp.route("/items/<int:item_id>/edit", methods=["POST"])
@login_required
def edit_item(item_id):
    """Rename or retype an item (owner only). Where it is and its status are
    sent back unchanged; those only change through /status, which logs them."""
    user_id = current_user_id()
    current = api_client.get_item_detail(user_id, item_id)
    api_client.update_item(user_id, item_id, form_int("item_type_id"),
                           current["storage_id"], current["status"], form_text("name"))
    flash("Saved the item.", "success")
    return redirect(url_for("items.item_detail", item_id=item_id))


@bp.route("/items/<int:item_id>/retire", methods=["POST"])
@login_required
def retire_item(item_id):
    api_client.retire_item(current_user_id(), item_id)
    flash("Retired the item. Its history is kept.", "success")
    offer_undo("items.restore_item", item_id=item_id)
    return redirect(url_for("items.items"))


@bp.route("/items/<int:item_id>/restore", methods=["POST"])
@login_required
def restore_item(item_id):
    api_client.restore_item(current_user_id(), item_id)
    flash("Restored the item.", "success")
    return redirect(url_for("items.item_detail", item_id=item_id))


# --- Bulk retire (owner only) --------------------------------------------------

def _checked_ids():
    """The item ids ticked on the Items page, in order, without repeats.
    Undo sends them back as one comma-separated field."""
    raw = request.form.getlist("item_ids")
    if len(raw) == 1 and "," in raw[0]:
        raw = raw[0].split(",")
    ids = []
    for value in raw:
        value = value.strip()
        if value.isdigit() and int(value) not in ids:
            ids.append(int(value))
    return ids


def _plural(n):
    return f"{n} item{'s' if n != 1 else ''}"


def _for_each(ids, action):
    """Run `action(user_id, item_id)` on each id. One failure (say, an item
    in a business where the user is only an employee) doesn't stop the rest.
    Returns (done_ids, first_error_message)."""
    user_id = current_user_id()
    done, first_error = [], None
    for item_id in ids:
        try:
            action(user_id, item_id)
        except api_client.ApiError as e:
            first_error = first_error or e.message
        else:
            done.append(item_id)
    return done, first_error


@bp.route("/items/retire", methods=["POST"])
@login_required
def bulk_retire_items():
    """Retire every ticked item. Uses the same one-item endpoint as the
    item page, so the API still checks the owner role on each one."""
    ids = _checked_ids()
    if not ids:
        flash("Tick at least one item to retire.", "error")
        return redirect(url_for("items.items"))

    done, error = _for_each(ids, api_client.retire_item)
    # Error first: the toast's Undo button goes on the last message.
    if error:
        flash(f"Couldn't retire {_plural(len(ids) - len(done))}: {error}", "error")
    if done:
        flash(f"Retired {_plural(len(done))}. Their history is kept.", "success")
        offer_undo("items.bulk_restore_items",
                   fields={"item_ids": ",".join(str(i) for i in done)})
    return redirect(url_for("items.items"))


@bp.route("/items/restore", methods=["POST"])
@login_required
def bulk_restore_items():
    """Undo for a bulk retire: restore every item it retired."""
    ids = _checked_ids()
    done, error = _for_each(ids, api_client.restore_item)
    if error:
        flash(f"Couldn't restore {_plural(len(ids) - len(done))}: {error}", "error")
    if done:
        flash(f"Restored {_plural(len(done))}.", "success")
    return redirect(url_for("items.items"))


# --- Movement history search and export (REQ-13) ----------------------------

def _movement_filters():
    """The search form's filters from the query string, leaving out blanks."""
    filters = {}
    for name in ("item_id", "item_type_id", "building_id"):
        value = request.args.get(name, type=int)
        if value is not None:
            filters[name] = value
    for name in ("status", "date_from", "date_to", "q"):
        value = request.args.get(name, "").strip()
        if value:
            filters[name] = value
    return filters


@bp.route("/movements")
@login_required
def movements():
    user_id = current_user_id()
    filters = _movement_filters()
    buildings = [b for biz in api_client.get_dashboard(user_id) for b in biz["buildings"]]
    return render_template(
        "movements.html",
        rows=api_client.search_movements(user_id, **filters),
        filters=filters,
        item_types=api_client.get_item_types(user_id),
        buildings=buildings,
        statuses=api_client.ITEM_STATUSES,
    )


@bp.route("/movements/export.csv")
@login_required
def export_movements():
    """The same rows as the search, as a CSV download."""
    csv_text = api_client.export_movements_csv(current_user_id(), **_movement_filters())
    return Response(
        csv_text,
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=movement_history.csv"},
    )
