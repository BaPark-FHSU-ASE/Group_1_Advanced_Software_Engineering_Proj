"""
Read-only reports (REQ-16, REQ-23).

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
