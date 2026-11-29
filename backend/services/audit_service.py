"""Append-only audit logging helper and activity/event-history queries (Tasks B & C)."""
import json
from flask import has_request_context, request, session
from backend.database import db_session, json_int_expr

_SENSITIVE_KEYS = {
    "password",
    "password_hash",
    "token",
    "qr_token",
    "secret",
    "card",
    "card_number",
    "cvv",
    "gateway_signature",
    "razorpay_signature",
}


def _sanitize_details(obj):
    """Strip sensitive credential/token fields before persisting JSON audit details."""
    if isinstance(obj, dict):
        cleaned = {}
        for k, v in obj.items():
            if str(k).lower() in _SENSITIVE_KEYS:
                continue
            cleaned[k] = _sanitize_details(v)
        return cleaned
    if isinstance(obj, list):
        return [_sanitize_details(item) for item in obj]
    return obj


def log_action(
    action,
    entity_type=None,
    entity_id=None,
    details=None,
    user_id=None,
    role=None,
    ip_address=None,
):
    """Append one immutable row to audit_logs after an action succeeds."""
    in_req = has_request_context()
    resolved_user_id = user_id if user_id is not None else (session.get("user_id") if in_req else None)
    resolved_role = role if role is not None else (session.get("role") if in_req else None)
    if resolved_user_id is None or not resolved_role:
        return None

    resolved_ip = ip_address if ip_address is not None else (request.remote_addr if in_req else None)
    safe_details = _sanitize_details(details) if details is not None else None
    serialized = json.dumps(safe_details) if safe_details is not None else None

    with db_session() as (_conn, cursor):
        cursor.execute(
            """
            INSERT INTO audit_logs (user_id, role, action, entity_type, entity_id, details, ip_address)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(resolved_user_id),
                str(resolved_role),
                str(action),
                str(entity_type) if entity_type is not None else None,
                int(entity_id) if entity_id is not None else None,
                serialized,
                resolved_ip,
            ),
        )
        return cursor.lastrowid


def _parse_audit_row(row):
    item = dict(row)
    raw = item.get("details")
    if raw:
        try:
            item["details_obj"] = json.loads(raw)
        except Exception:
            item["details_obj"] = {}
    else:
        item["details_obj"] = {}
    return item


def get_activity_timeline(user_id, event_id=None, limit=50):
    """Fetch latest user-scoped activity entries with optional event filter."""
    with db_session() as (_conn, cursor):
        base_sql = """
            SELECT
                a.id,
                a.user_id,
                a.role,
                a.action,
                a.entity_type,
                a.entity_id,
                a.details,
                a.ip_address,
                a.created_at,
                COALESCE(e_direct.title, e_booking.title, e_pred.title) AS event_title,
                COALESCE(e_direct.event_id, e_booking.event_id, e_pred.event_id) AS resolved_event_id
            FROM audit_logs a
            LEFT JOIN events e_direct ON a.entity_type = 'event' AND a.entity_id = e_direct.event_id
            LEFT JOIN bookings bk ON a.entity_type = 'booking' AND a.entity_id = bk.booking_id
            LEFT JOIN events e_booking ON bk.event_id = e_booking.event_id
            LEFT JOIN predictions pr ON a.entity_type = 'prediction' AND a.entity_id = pr.prediction_id
            LEFT JOIN events e_pred ON pr.event_id = e_pred.event_id
            WHERE a.user_id = ?
        """
        params = [int(user_id)]
        if event_id is not None:
            json_ev_expr = json_int_expr("a.details", "event_id")
            base_sql += f"""
              AND (
                  (a.entity_type = 'event' AND a.entity_id = ?)
                  OR COALESCE(bk.event_id, pr.event_id) = ?
                  OR {json_ev_expr} = ?
              )
            """
            ev_int = int(event_id)
            params.extend([ev_int, ev_int, ev_int])

        base_sql += " ORDER BY a.created_at DESC, a.id DESC LIMIT ?"
        params.append(int(limit))
        rows = cursor.execute(base_sql, params).fetchall()

    return [_parse_audit_row(r) for r in rows]


def get_event_audit_history(event_id):
    """Fetch full audit trail for one event cleanly ordered chronologically."""
    json_ev_expr = json_int_expr("a.details", "event_id")
    with db_session() as (_conn, cursor):
        rows = cursor.execute(
            f"""
            SELECT
                a.id,
                a.created_at,
                a.action,
                a.entity_type,
                a.entity_id,
                a.details,
                a.user_id,
                a.role
            FROM audit_logs a
            LEFT JOIN bookings bk ON a.entity_type = 'booking' AND a.entity_id = bk.booking_id
            LEFT JOIN predictions pr ON a.entity_type = 'prediction' AND a.entity_id = pr.prediction_id
            WHERE (a.entity_type = 'event' AND a.entity_id = ?)
               OR bk.event_id = ?
               OR pr.event_id = ?
               OR {json_ev_expr} = ?
            ORDER BY a.created_at ASC, a.id ASC
            """,
            (int(event_id), int(event_id), int(event_id), int(event_id)),
        ).fetchall()

    return [_parse_audit_row(r) for r in rows]
