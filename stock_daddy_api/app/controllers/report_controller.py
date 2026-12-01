"""
Read-only reports (REQ-8, REQ-16, REQ-23, UI-REQ-1 to UI-REQ-5).

GET ?user_id= instead of a route for business_id, since a report covers
every active business the caller belongs to, not just one. Owners and
employees both get the same data - a report can't be used to change
anything, so there's nothing to restrict by role.
"""

from flask import Blueprint, jsonify

from app.Validation_Helper import require_query_int
from app.repositories import report_repository

report_bp = Blueprint("report_bp", __name__)


@report_bp.route("/reports/compliance", methods=["GET"])
def get_compliance_report():
    user_id = require_query_int("user_id")
    business_ids = report_repository.member_business_ids(user_id)
    return jsonify(report_repository.get_compliance(business_ids))


@report_bp.route("/reports/aged-items", methods=["GET"])
def get_aged_items_report():
    user_id = require_query_int("user_id")
    business_ids = report_repository.member_business_ids(user_id)
    return jsonify(report_repository.get_aged_items(business_ids))


# --- Page reports (API_CONTRACT.md) ------------------------------------------
# Read-only, ?user_id=. A record that doesn't exist and one that isn't the
# caller's both answer 404, so ids can't be probed (NF-REQ-12).

def _not_found(kind):
    return jsonify({"error": f"{kind} not found"}), 404


@report_bp.route("/reports/dashboard", methods=["GET"])
def get_dashboard_report():
    user_id = require_query_int("user_id")
    return jsonify(report_repository.get_dashboard(report_repository.member_roles(user_id)))


@report_bp.route("/reports/buildings/<int:building_id>", methods=["GET"])
def get_building_report(building_id):
    user_id = require_query_int("user_id")
    report = report_repository.get_building(report_repository.member_roles(user_id), building_id)
    return jsonify(report) if report is not None else _not_found("Building")


@report_bp.route("/reports/storages/<int:storage_id>", methods=["GET"])
def get_storage_report(storage_id):
    user_id = require_query_int("user_id")
    report = report_repository.get_storage(report_repository.member_roles(user_id), storage_id)
    return jsonify(report) if report is not None else _not_found("Storage unit")


@report_bp.route("/reports/items", methods=["GET"])
def get_items_report():
    user_id = require_query_int("user_id")
    return jsonify(report_repository.get_items(report_repository.member_roles(user_id)))


@report_bp.route("/reports/items/<int:item_id>", methods=["GET"])
def get_item_report(item_id):
    user_id = require_query_int("user_id")
    report = report_repository.get_item(report_repository.member_roles(user_id), item_id)
    return jsonify(report) if report is not None else _not_found("Item")


@report_bp.route("/reports/expired_items", methods=["GET"])
def get_expired_items_report():
    """Same rows as /reports/aged-items, keyed the way the frontend reads them."""
    user_id = require_query_int("user_id")
    business_ids = report_repository.member_business_ids(user_id)
    return jsonify([
        {
            "id": row["item_id"],
            "name": row["name"],
            "type": row["type"],
            "status": row["status"],
            "age_days": row["age_days"],
            "service_life_days": row["service_life_days"],
            "days_over": row["days_over"],
        }
        for row in report_repository.get_aged_items(business_ids)
    ])


@report_bp.route("/reports/storage_choices", methods=["GET"])
def get_storage_choices_report():
    user_id = require_query_int("user_id")
    business_ids = report_repository.member_business_ids(user_id)
    return jsonify(report_repository.get_storage_choices(business_ids))
