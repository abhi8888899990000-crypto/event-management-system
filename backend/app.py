import functools
import os
import sys
from flask import Flask, jsonify, request, send_from_directory, session
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix
import pandas as pd

# Add project root to sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from backend.config import DATASET_PATH, PORT, SECRET_KEY
from backend.database import init_db, is_postgres
from backend.ml.pipeline import ml_service
from backend.ml.preprocessor import NumericValidationError, SchemaValidationError, validate_schema
from backend.ml.recommender import recommend_events
from backend.ml.train import train_and_save_pipeline, train_and_select_best_model
from backend.services.analytics_service import (
    get_attribute_distributions,
    get_organizer_event_bookings,
    get_overview_metrics,
    get_prediction_with_owner,
    get_recent_predictions,
    record_corrected_prediction,
)
from backend.services.audit_service import (
    get_activity_timeline,
    get_event_audit_history,
    log_action,
)
from backend.services.auth_service import authenticate_user, register_user, seed_default_users, switch_user_role
from backend.services.booking_service import create_booking, get_user_bookings
from backend.services.event_service import (
    create_event,
    delete_event,
    get_all_events,
    get_event_by_id,
    normalize_existing_dataset_ticket_prices,
    recalibrate_over_capacity_predictions,
    seed_events_if_empty,
    update_event,
    validate_event_payload,
)
from backend.services.payment_service import (
    complete_test_mode_checkout,
    create_razorpay_order,
    verify_razorpay_payment,
)
from backend.services.qr_service import get_ticket_event_owner, verify_and_checkin_ticket

frontend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "frontend"))
app = Flask(__name__, static_folder=frontend_dir, static_url_path="")
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)
app.secret_key = SECRET_KEY
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
if os.environ.get("RENDER") == "true":
    app.config["SESSION_COOKIE_SECURE"] = True
CORS(app, supports_credentials=True)

init_db()
seed_default_users()
seed_events_if_empty(limit=120)
normalize_existing_dataset_ticket_prices()
recalibrate_over_capacity_predictions()


# ==================== AUTH DECORATORS & SESSION HELPERS ====================
def _set_session_user(user):
    session["user_id"] = user["user_id"]
    session["name"] = user["name"]
    session["email"] = user["email"]
    session["role"] = user["role"]


def login_required(fn):
    """Plan Step 2: Require authenticated Flask session."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            return jsonify({
                "success": False,
                "error_code": "AUTH_REQUIRED",
                "error": "Authentication required. Please sign in to continue.",
            }), 401
        return fn(*args, **kwargs)
    return wrapper


def role_required(*allowed_roles):
    """Plan Step 2: Require one of allowed_roles on authenticated session."""
    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            role = session.get("role")
            if role not in allowed_roles:
                return jsonify({
                    "success": False,
                    "error_code": "FORBIDDEN_ROLE",
                    "error": f"Access restricted to {', '.join(allowed_roles)} role.",
                }), 403
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def _parse_int_query_param(name, default, minimum=0):
    raw = request.args.get(name)
    if raw is None or raw == "":
        return default
    try:
        val = int(raw)
    except ValueError as exc:
        raise ValueError(f"Query parameter '{name}' must be an integer, got '{raw}'.") from exc
    if minimum is not None and val < minimum:
        raise ValueError(f"Query parameter '{name}' must be >= {minimum}, got {val}.")
    return val


def _ensure_event_owner(event_id):
    """Verify event exists and belongs to the currently authenticated organizer."""
    ev = get_event_by_id(event_id)
    if not ev:
        return None, (jsonify({"success": False, "error": "Event not found"}), 404)
    if ev.get("source") != "organizer" or ev.get("organizer_id") != session.get("user_id"):
        return None, (
            jsonify({
                "success": False,
                "error_code": "FORBIDDEN_OWNER",
                "error": "You do not have permission to access or modify another organizer's event.",
            }),
            403,
        )
    return ev, None


# ==================== STATIC / FRONTEND ROUTES ====================
@app.route("/api/health", methods=["GET"])
def api_health():
    return jsonify({"status": "ok", "database": "postgres" if is_postgres() else "sqlite"}), 200


@app.route("/")
def index():
    return send_from_directory(frontend_dir, "index.html")


@app.route("/<path:path>")
def static_proxy(path):
    if path.startswith("api/"):
        return jsonify({"success": False, "error": f"API endpoint '/{path}' not found."}), 404
    file_path = os.path.join(frontend_dir, path)
    if os.path.exists(file_path):
        return send_from_directory(frontend_dir, path)
    return send_from_directory(frontend_dir, "index.html")


# ==================== AUTHENTICATION API ====================
@app.route("/api/auth/register", methods=["POST"])
def api_register():
    data = request.get_json() or {}
    try:
        user = register_user(
            name=data.get("name"),
            email=data.get("email"),
            password=data.get("password"),
            role=data.get("role", "user"),
            username=data.get("username"),
        )
        _set_session_user(user)
        return jsonify({"success": True, "user": user}), 201
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400


@app.route("/api/auth/login", methods=["POST"])
def api_login():
    data = request.get_json() or {}
    user = authenticate_user(
        email=data.get("email"),
        password=data.get("password"),
        username=data.get("username"),
    )
    if not user:
        return jsonify({"success": False, "error": "Invalid username or password."}), 401
    _set_session_user(user)
    log_action(
        "LOGIN",
        entity_type="user",
        entity_id=user["user_id"],
        details={"username": user["name"], "email": user["email"]},
        user_id=user["user_id"],
        role=user["role"],
    )
    return jsonify({"success": True, "user": user}), 200


@app.route("/api/auth/logout", methods=["POST"])
def api_logout():
    session.clear()
    return jsonify({"success": True, "message": "Signed out successfully."}), 200


@app.route("/api/auth/switch-role", methods=["POST"])
@login_required
def api_switch_role():
    data = request.get_json() or {}
    target_role = data.get("role")
    try:
        user = switch_user_role(session["user_id"], target_role)
        _set_session_user(user)
        return jsonify({"success": True, "user": user}), 200
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400


@app.route("/api/auth/me", methods=["GET"])
def api_auth_me():
    if not session.get("user_id"):
        return jsonify({"authenticated": False, "user": None}), 200
    return jsonify({
        "authenticated": True,
        "user": {
            "user_id": session["user_id"],
            "name": session["name"],
            "username": session["name"],
            "email": session["email"],
            "role": session["role"],
        },
    }), 200


# ==================== EVENT API ====================
@app.route("/api/events", methods=["GET"])
def api_get_events():
    search = request.args.get("search")
    event_type = request.args.get("event_type")
    location = request.args.get("location")
    try:
        limit = _parse_int_query_param("limit", 100, minimum=1)
        offset = _parse_int_query_param("offset", 0, minimum=0)
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400

    # Organizer sessions only see their own organizer-created events
    is_organizer = session.get("role") in ("organizer", "admin")
    events = get_all_events(
        limit=limit,
        offset=offset,
        search=search,
        event_type=event_type,
        location=location,
        organizer_id=session["user_id"] if is_organizer else None,
        source="organizer" if is_organizer else None,
    )
    return jsonify({"success": True, "count": len(events), "events": events})


@app.route("/api/events/<int:event_id>", methods=["GET"])
def api_get_event(event_id):
    if session.get("role") in ("organizer", "admin"):
        ev, err_resp = _ensure_event_owner(event_id)
        if err_resp:
            return err_resp
        return jsonify({"success": True, "event": ev})

    ev = get_event_by_id(event_id)
    if not ev:
        return jsonify({"success": False, "error": "Event not found"}), 404
    return jsonify({"success": True, "event": ev})


@app.route("/api/events", methods=["POST"])
@login_required
@role_required("organizer", "admin")
def api_create_event():
    data = request.get_json() or {}
    try:
        ev = create_event(data, organizer_id=session["user_id"])
        log_action(
            "EVENT_CREATED",
            entity_type="event",
            entity_id=ev["event_id"],
            details={
                "event_id": ev["event_id"],
                "title": ev["title"],
                "location": ev["location"],
                "capacity": ev["capacity"],
                "ticket_price": ev["ticket_price"],
                "predicted_attendance": ev.get("predicted_attendance"),
            },
        )
        return jsonify({"success": True, "event": ev}), 201
    except (NumericValidationError, ValueError) as e:
        return jsonify({"success": False, "error": str(e)}), 400
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 400


@app.route("/api/events/<int:event_id>", methods=["PUT"])
@login_required
@role_required("organizer", "admin")
def api_update_event(event_id):
    _ev, err_resp = _ensure_event_owner(event_id)
    if err_resp:
        return err_resp

    data = request.get_json() or {}
    try:
        ev = update_event(event_id, data)
    except (NumericValidationError, ValueError) as e:
        return jsonify({"success": False, "error": str(e)}), 400
    if not ev:
        return jsonify({"success": False, "error": "Event not found"}), 404
    log_action(
        "EVENT_UPDATED",
        entity_type="event",
        entity_id=event_id,
        details={"event_id": event_id, "title": ev["title"], "updated_fields": sorted(data.keys())},
    )
    return jsonify({"success": True, "event": ev})


@app.route("/api/events/<int:event_id>", methods=["DELETE"])
@login_required
@role_required("organizer", "admin")
def api_delete_event(event_id):
    _ev, err_resp = _ensure_event_owner(event_id)
    if err_resp:
        return err_resp

    deleted = delete_event(event_id)
    if not deleted:
        return jsonify({"success": False, "error": "Event not found"}), 404
    return jsonify({"success": True, "message": "Event deleted successfully."})


@app.route("/api/events/<int:event_id>/bookings", methods=["GET"])
@login_required
@role_required("organizer", "admin")
def api_event_bookings(event_id):
    _ev, err_resp = _ensure_event_owner(event_id)
    if err_resp:
        return err_resp
    rows = get_organizer_event_bookings(event_id)
    return jsonify({"success": True, "count": len(rows), "bookings": rows})


@app.route("/api/events/<int:event_id>/audit", methods=["GET"])
@login_required
@role_required("organizer", "admin")
def api_event_audit(event_id):
    _ev, err_resp = _ensure_event_owner(event_id)
    if err_resp:
        return err_resp
    history = get_event_audit_history(event_id)
    return jsonify({"success": True, "event_id": event_id, "audit": history})


# ==================== BOOKING, PAYMENT (RAZORPAY TEST MODE) & TICKETING API ====================
@app.route("/api/bookings", methods=["POST"])
@login_required
def api_book_ticket():
    data = request.get_json() or {}
    user_id = session.get("user_id") or data.get("user_id")
    event_id = data.get("event_id")
    quantity = data.get("quantity", 1)

    if not user_id or not event_id:
        return jsonify({"success": False, "error": "user_id and event_id are required."}), 400

    try:
        booking = create_booking(user_id=user_id, event_id=event_id, quantity=quantity)
        log_action(
            "BOOKING_CREATED",
            entity_type="booking",
            entity_id=booking["booking_id"],
            details={
                "event_id": booking["event_id"],
                "event_title": booking["event_title"],
                "quantity": booking["quantity"],
                "total_amount": booking["total_amount"],
            },
        )
        return jsonify({"success": True, "booking": booking}), 201
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 400


@app.route("/api/bookings/my", methods=["GET"])
@login_required
def api_my_bookings():
    user_id = session.get("user_id") or request.args.get("user_id")
    bookings = get_user_bookings(user_id)
    return jsonify({"success": True, "count": len(bookings), "bookings": bookings})


@app.route("/api/payments/create-order", methods=["POST"])
@login_required
def api_create_payment_order():
    data = request.get_json() or {}
    booking_id = data.get("booking_id")
    if not booking_id:
        return jsonify({"success": False, "error": "booking_id is required."}), 400
    try:
        order = create_razorpay_order(booking_id)
        return jsonify({"success": True, "order": order}), 201
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 400


@app.route("/api/payments/verify", methods=["POST"])
@login_required
def api_verify_payment():
    data = request.get_json() or {}
    booking_id = data.get("booking_id")
    if not booking_id:
        return jsonify({"success": False, "error": "booking_id is required."}), 400
    try:
        result = verify_razorpay_payment(
            booking_id=booking_id,
            gateway_order_id=data.get("gateway_order_id"),
            gateway_payment_id=data.get("gateway_payment_id"),
            gateway_signature=data.get("gateway_signature"),
        )
        if result.get("success") and result.get("status") == "paid":
            log_action(
                "PAYMENT_SUCCESS",
                entity_type="booking",
                entity_id=int(booking_id),
                details={
                    "event_id": result.get("event_id"),
                    "event_title": result.get("event_title"),
                    "amount": result.get("total_amount"),
                    "gateway_order_id": result.get("gateway_order_id"),
                },
            )
        return jsonify(result), 200
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 400


@app.route("/api/payments/test-checkout", methods=["POST"])
@login_required
def api_test_checkout():
    """Interactive Razorpay Test Mode checkout endpoint."""
    data = request.get_json() or {}
    booking_id = data.get("booking_id")
    gateway_order_id = data.get("gateway_order_id")
    simulate_success = bool(data.get("simulate_success", True))
    if not booking_id or not gateway_order_id:
        return jsonify({"success": False, "error": "booking_id and gateway_order_id are required."}), 400
    try:
        result = complete_test_mode_checkout(booking_id, gateway_order_id, simulate_success=simulate_success)
        if result.get("success") and result.get("status") == "paid":
            log_action(
                "PAYMENT_SUCCESS",
                entity_type="booking",
                entity_id=int(booking_id),
                details={
                    "event_id": result.get("event_id"),
                    "event_title": result.get("event_title"),
                    "amount": result.get("total_amount"),
                    "gateway_order_id": result.get("gateway_order_id"),
                },
            )
        status = 200 if result.get("success") else 400
        return jsonify(result), status
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 400


# ==================== QR CHECK-IN API ====================
@app.route("/api/checkin/verify", methods=["POST"])
@login_required
@role_required("organizer", "admin")
def api_verify_checkin():
    data = request.get_json() or {}
    qr_token = data.get("qr_token")
    scanner_name = data.get("scanner_name", "Gate 1 Mobile Scanner")

    if not qr_token:
        return jsonify({"success": False, "error": "qr_token is required"}), 400

    owner_row = get_ticket_event_owner(qr_token)
    if owner_row and (owner_row.get("source") != "organizer" or owner_row.get("organizer_id") != session.get("user_id")):
        return jsonify({
            "success": False,
            "error_code": "FORBIDDEN_OWNER",
            "error": "You cannot check in tickets belonging to another organizer's event.",
        }), 403

    result = verify_and_checkin_ticket(qr_token=qr_token, checkin_by=scanner_name)
    if result.get("success") and result.get("ticket"):
        t = result["ticket"]
        log_action(
            "CHECK_IN",
            entity_type="booking",
            entity_id=t["booking_id"],
            details={
                "event_id": t["event_id"],
                "event_title": t["event_title"],
                "ticket_code": t["ticket_code"],
                "attendee_name": t["attendee_name"],
                "seats": t.get("quantity", 1),
            },
        )
    status_code = 200 if result["success"] else 400
    return jsonify(result), status_code


# ==================== ML & PREFERENCE RANKING API ====================
@app.route("/api/ml/recommend", methods=["POST"])
def api_recommend():
    data = request.get_json() or {}
    user_id = session.get("user_id") or data.get("user_id")

    try:
        res = recommend_events(prefs=data, user_id=user_id)
        return jsonify(res), 200
    except NumericValidationError as nve:
        return jsonify({"status": "validation_error", "field": nve.field_name, "error": str(nve)}), 400
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


@app.route("/api/ml/models", methods=["GET"])
def api_ml_models():
    return jsonify(ml_service.get_model_info()), 200


@app.route("/api/ml/predict", methods=["POST"])
@login_required
@role_required("organizer", "admin")
def api_ml_predict():
    """
    Plan Step 3: Organizer /predict endpoint returning expected attendance + capacity comparison.
    Supports either SRS keys ("Event Type", ...) or snake_case event form keys ("event_type", ...).
    """
    data = request.get_json() or {}
    try:
        # Support direct snake_case event form payload OR raw 11-column model keys cleanly
        normalized_input = {
            "title": data.get("title", "Preview Event"),
            "event_type": data.get("event_type", data.get("Event Type", "Conference")),
            "location": data.get("location", data.get("Location", "Lagos")),
            "weather": data.get("weather", data.get("Weather", "Sunny")),
            "day_of_week": data.get("day_of_week", data.get("Day of Week", "Saturday")),
            "ticket_price": data.get("ticket_price", data.get("Ticket Price", 0.0)),
            "number_of_speakers": data.get("number_of_speakers", data.get("Number of Speakers", 1)),
            "duration_hours": data.get("duration_hours", data.get("Duration", 2.0)),
            "topic": data.get("topic", data.get("Topic", "Technology")),
            "sponsor": data.get("sponsor", data.get("Sponsor", "Yes")),
            "marketing_budget": data.get("marketing_budget", data.get("Marketing Budget", 0.0)),
            "social_media_promotion": data.get("social_media_promotion", data.get("Social Media Promotion", 1)),
            "capacity": data.get("capacity", 1000),
        }
        cleaned = validate_event_payload(normalized_input)
        df_single = pd.DataFrame([{
            "Event Type": cleaned["event_type"],
            "Location": cleaned["location"],
            "Weather": cleaned["weather"],
            "Day of Week": cleaned["day_of_week"],
            "Ticket Price": cleaned["ticket_price"],
            "Number of Speakers": cleaned["number_of_speakers"],
            "Duration": cleaned["duration_hours"],
            "Topic": cleaned["topic"],
            "Sponsor": cleaned["sponsor"],
            "Marketing Budget": cleaned["marketing_budget"],
            "Social Media Promotion": bool(cleaned["social_media_promotion"]),
            "capacity": cleaned["capacity"],
        }])
        target_event_id = data.get("event_id")
        if target_event_id is not None:
            _ev, err_resp = _ensure_event_owner(int(target_event_id))
            if err_resp:
                return err_resp

        preds = ml_service.predict_attendance(df_single, log_predictions=False)
        pred = preds[0] if preds else None
        est_count = round(pred["predicted_attendance"]) if pred else 0
        cap = cleaned["capacity"]
        model_info = ml_service.get_model_info()
        log_action(
            "PREDICTION_RUN",
            entity_type="event",
            entity_id=int(target_event_id) if target_event_id is not None else None,
            details={
                "inputs": {
                    "event_type": cleaned["event_type"],
                    "location": cleaned["location"],
                    "topic": cleaned["topic"],
                    "ticket_price": cleaned["ticket_price"],
                    "capacity": cap,
                    "marketing_budget": cleaned["marketing_budget"],
                },
                "predicted": pred["predicted_attendance"] if pred else 0,
                "model": pred.get("model_version") if pred else model_info.get("version_name"),
            },
        )
        return jsonify({
            "success": True,
            "predicted_attendance": pred["predicted_attendance"] if pred else 0,
            "capacity": cap,
            "estimate_summary": f"Predicted {est_count:,} of {cap:,} seats",
            "mae": model_info.get("level_1_mae") or model_info.get("level_0_mae"),
            "prediction": pred,
        }), 200
    except NumericValidationError as nve:
        return jsonify({"success": False, "field": nve.field_name, "error": str(nve)}), 400
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 400


@app.route("/api/ml/validate-dataset", methods=["POST"])
@login_required
@role_required("organizer", "admin")
def api_validate_dataset():
    custom_path = (request.get_json() or {}).get("csv_path", DATASET_PATH)
    if not os.path.exists(custom_path):
        return jsonify({"status": "error", "error": f"File not found: {custom_path}"}), 404

    try:
        df = pd.read_csv(custom_path, nrows=1000)
        report = validate_schema(df)
        with open(custom_path, "r", encoding="utf-8", errors="ignore") as f:
            total_lines = max(0, sum(1 for _ in f) - 1)
        report["total_dataset_rows"] = total_lines
        return jsonify({"status": "valid", "report": report}), 200
    except SchemaValidationError as sve:
        return jsonify({"status": "invalid_schema", "missing_columns": sve.missing_columns, "error": str(sve)}), 400
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 400


@app.route("/api/ml/train", methods=["POST"])
@login_required
@role_required("organizer", "admin")
def api_train_model():
    data = request.get_json() or {}
    max_rows = data.get("max_rows", 50000)
    model_type = data.get("model_type")
    try:
        if model_type in ("linear", "random_forest"):
            version_name = data.get("version_name", f"v1.0-{model_type}")
            meta = train_and_save_pipeline(max_rows=max_rows, model_type=model_type, version_name=version_name)
        else:
            meta = train_and_select_best_model(max_rows=max_rows)
        ml_service.load_latest_model()
        return jsonify({"success": True, "metadata": meta}), 200
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


# ==================== ANALYTICS, AUDIT & PREDICTION API ====================
@app.route("/api/analytics/overview", methods=["GET"])
@login_required
@role_required("organizer", "admin")
def api_analytics_overview():
    return jsonify(get_overview_metrics(session["user_id"]))


@app.route("/api/analytics/distribution", methods=["GET"])
@login_required
@role_required("organizer", "admin")
def api_analytics_distribution():
    return jsonify(get_attribute_distributions(session["user_id"]))


@app.route("/api/analytics/predictions", methods=["GET"])
@login_required
@role_required("organizer", "admin")
def api_recent_predictions():
    try:
        limit = _parse_int_query_param("limit", 20, minimum=1)
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    return jsonify(get_recent_predictions(session["user_id"], limit=limit))


@app.route("/api/analytics/activity", methods=["GET"])
@login_required
def api_analytics_activity():
    try:
        limit = _parse_int_query_param("limit", 50, minimum=1)
        event_id = _parse_int_query_param("event_id", None, minimum=1)
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400

    if event_id is not None and session.get("role") in ("organizer", "admin"):
        _ev, err_resp = _ensure_event_owner(event_id)
        if err_resp:
            return err_resp

    entries = get_activity_timeline(session["user_id"], event_id=event_id, limit=limit)
    return jsonify({"success": True, "count": len(entries), "activity": entries})


@app.route("/api/predictions/<int:prediction_id>/correct", methods=["POST"])
@login_required
@role_required("organizer", "admin")
def api_correct_prediction(prediction_id):
    pred_owner = get_prediction_with_owner(prediction_id)
    if not pred_owner:
        return jsonify({"success": False, "error": "Prediction record not found"}), 404
    if pred_owner.get("source") != "organizer" or pred_owner.get("organizer_id") != session.get("user_id"):
        return jsonify({
            "success": False,
            "error_code": "FORBIDDEN_OWNER",
            "error": "You do not have permission to modify another organizer's prediction.",
        }), 403

    data = request.get_json() or {}
    val = data.get("corrected_value")
    if val is None:
        return jsonify({"success": False, "error": "corrected_value is required"}), 400

    try:
        updated = record_corrected_prediction(prediction_id, val)
        if not updated:
            return jsonify({"success": False, "error": "Prediction record not found"}), 404
        log_action(
            "PREDICTION_CORRECTED",
            entity_type="prediction",
            entity_id=prediction_id,
            details={
                "event_id": pred_owner["event_id"],
                "event_title": pred_owner["event_title"],
                "predicted_value": pred_owner["predicted_value"],
                "corrected_value": float(val),
            },
        )
        return jsonify({"success": True, "message": "Corrected value recorded successfully."})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 400


if __name__ == "__main__":
    print(f"[*] Starting AI-Powered Event Management System on http://127.0.0.1:{PORT}")
    app.run(host="0.0.0.0", port=PORT, debug=False)
