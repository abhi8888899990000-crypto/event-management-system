import json
import pandas as pd
from backend.database import db_session
from backend.ml.pipeline import ml_service
from backend.ml.preprocessor import NumericValidationError, normalize_bool_category, validate_numeric_input


def parse_preference_filters(prefs):
    """
    Parse and validate user preferences for location, type, topic, day, weather,
    sponsor, social_media_promotion, and numeric price/speaker/budget ranges.
    """
    cleaned = {}

    for cat_field in ["event_type", "location", "weather", "day_of_week", "topic", "sponsor", "search"]:
        val = prefs.get(cat_field)
        if val and str(val).strip().lower() not in ["", "any", "all"]:
            cleaned[cat_field] = str(val).strip()

    smp = prefs.get("social_media_promotion")
    if smp is not None and str(smp).strip() != "" and str(smp).strip().lower() != "any":
        cleaned["social_media_promotion"] = 1 if normalize_bool_category(smp) == "True" else 0

    for num_field, min_allowed in [
        ("min_ticket_price", 0.0),
        ("max_ticket_price", 0.0),
        ("min_speakers", 0.0),
        ("max_speakers", 0.0),
        ("min_budget", 0.0),
        ("max_budget", 0.0),
    ]:
        if num_field in prefs and prefs[num_field] not in [None, ""]:
            cleaned[num_field] = validate_numeric_input(num_field, prefs[num_field], allow_none=False, min_val=min_allowed)

    for min_key, max_key in [
        ("min_ticket_price", "max_ticket_price"),
        ("min_speakers", "max_speakers"),
        ("min_budget", "max_budget"),
    ]:
        if min_key in cleaned and max_key in cleaned and cleaned[min_key] > cleaned[max_key]:
            raise NumericValidationError(min_key, f"{cleaned[min_key]} (cannot exceed {max_key}={cleaned[max_key]})")

    k = prefs.get("top_k", 10)
    cleaned["top_k"] = int(validate_numeric_input("top_k", k, allow_none=False, min_val=1.0))

    return cleaned


def calculate_event_similarity(event_row, prefs):
    """
    Simple transparent preference match score (Section 8: drop complex weight-tuning).
    Counts explicit selected criteria satisfied by the candidate and returns match ratio + reasons.
    """
    reasons = []
    checks = 0
    matched = 0

    cat_map = {
        "event_type": "Event Type",
        "location": "Location",
        "topic": "Topic",
        "weather": "Weather",
        "day_of_week": "Day of Week",
    }

    for pref_key, col_name in cat_map.items():
        pref_val = prefs.get(pref_key)
        if pref_val:
            checks += 1
            ev_val = str(event_row.get(col_name, event_row.get(pref_key, ""))).strip()
            if ev_val.lower() == pref_val.lower():
                matched += 1
                reasons.append(f"Matches {pref_key.replace('_', ' ')}: {ev_val}")

    if "sponsor" in prefs:
        checks += 1
        ev_sp = normalize_bool_category(event_row.get("Sponsor", event_row.get("sponsor", "")))
        pref_sp = normalize_bool_category(prefs["sponsor"])
        if ev_sp == pref_sp:
            matched += 1
            reasons.append(f"Sponsor status: {'Yes' if ev_sp == 'True' else 'No'}")

    if "social_media_promotion" in prefs:
        checks += 1
        ev_smp = 1 if normalize_bool_category(event_row.get("Social Media Promotion", event_row.get("social_media_promotion", 0))) == "True" else 0
        if ev_smp == prefs["social_media_promotion"]:
            matched += 1
            reasons.append("Matches promotion preference")

    if "min_ticket_price" in prefs or "max_ticket_price" in prefs:
        checks += 1
        price = float(event_row.get("Ticket Price", event_row.get("ticket_price", 0.0)))
        has_min = "min_ticket_price" in prefs
        has_max = "max_ticket_price" in prefs
        min_p = prefs.get("min_ticket_price", 0.0)
        max_p = prefs.get("max_ticket_price", float("inf"))
        if min_p <= price <= max_p:
            matched += 1
            if has_min and has_max:
                reasons.append(f"Ticket price ₹{price:.0f} within [₹{min_p:.0f}–₹{max_p:.0f}]")
            elif has_min:
                reasons.append(f"Ticket price ₹{price:.0f} meets minimum ₹{min_p:.0f}")
            else:
                reasons.append(f"Ticket price ₹{price:.0f} within budget ≤ ₹{max_p:.0f}")
        else:
            dist = (min_p - price) if price < min_p else (price - max_p)
            scale = max(max_p if has_max else min_p, 100.0)
            matched += max(0.0, 1.0 - min(dist / scale, 1.0))

    ratio = (matched / checks) if checks > 0 else 1.0
    return ratio, reasons


def recommend_events(prefs, user_id=None):
    """
    Plan Step 4: Preference-based filtering & simple ranking.
    1. Filter events strictly by selected user preferences (location, type, topic, day, price range, etc.).
    2. Compute matching count and location breakdown.
    3. Estimate attendance and rank matched candidates simply by preference match + estimated turnout.
    4. Return clear 'no_match' status when zero events satisfy filters.
    """
    cleaned_prefs = parse_preference_filters(prefs)
    top_k = cleaned_prefs.get("top_k", 10)

    with db_session() as (_conn, cursor):
        rows = cursor.execute("SELECT * FROM events").fetchall()

    if not rows:
        return {
            "status": "empty",
            "message": "No events exist in the database yet.",
            "recommendations": [],
            "count": 0,
            "total_matching": 0,
            "location_counts": {},
        }

    df = pd.DataFrame([dict(r) for r in rows])
    filtered_df = df.copy()

    if "search" in cleaned_prefs:
        q = cleaned_prefs["search"].lower()
        filtered_df = filtered_df[
            filtered_df["title"].astype(str).str.lower().str.contains(q, regex=False)
            | filtered_df["topic"].astype(str).str.lower().str.contains(q, regex=False)
            | filtered_df["location"].astype(str).str.lower().str.contains(q, regex=False)
        ]

    for pref_col, db_col in [
        ("event_type", "event_type"),
        ("location", "location"),
        ("weather", "weather"),
        ("day_of_week", "day_of_week"),
        ("topic", "topic"),
    ]:
        if pref_col in cleaned_prefs:
            target = cleaned_prefs[pref_col].lower()
            filtered_df = filtered_df[filtered_df[db_col].astype(str).str.strip().str.lower() == target]

    if "sponsor" in cleaned_prefs:
        target_sp = normalize_bool_category(cleaned_prefs["sponsor"])
        filtered_df = filtered_df[filtered_df["sponsor"].apply(normalize_bool_category) == target_sp]

    if "social_media_promotion" in cleaned_prefs:
        filtered_df = filtered_df[filtered_df["social_media_promotion"].astype(int) == cleaned_prefs["social_media_promotion"]]

    if "min_ticket_price" in cleaned_prefs:
        filtered_df = filtered_df[filtered_df["ticket_price"] >= cleaned_prefs["min_ticket_price"]]
    if "max_ticket_price" in cleaned_prefs:
        filtered_df = filtered_df[filtered_df["ticket_price"] <= cleaned_prefs["max_ticket_price"]]
    if "min_speakers" in cleaned_prefs:
        filtered_df = filtered_df[filtered_df["number_of_speakers"] >= cleaned_prefs["min_speakers"]]
    if "max_speakers" in cleaned_prefs:
        filtered_df = filtered_df[filtered_df["number_of_speakers"] <= cleaned_prefs["max_speakers"]]
    if "min_budget" in cleaned_prefs:
        filtered_df = filtered_df[filtered_df["marketing_budget"] >= cleaned_prefs["min_budget"]]
    if "max_budget" in cleaned_prefs:
        filtered_df = filtered_df[filtered_df["marketing_budget"] <= cleaned_prefs["max_budget"]]

    if filtered_df.empty:
        return {
            "status": "no_match",
            "message": "No events match your hard constraints and selected preferences. Try broadening your location, type, or price filters.",
            "recommendations": [],
            "count": 0,
            "total_matching": 0,
            "total_satisfying_constraints": 0,
            "location_counts": {},
        }

    filtered_df = filtered_df.reset_index(drop=True)
    location_counts = {str(k): int(v) for k, v in filtered_df["location"].value_counts().items()}

    ml_candidates = pd.DataFrame({
        "event_id": filtered_df["event_id"],
        "Event Type": filtered_df["event_type"],
        "Location": filtered_df["location"],
        "Weather": filtered_df["weather"],
        "Day of Week": filtered_df["day_of_week"],
        "Ticket Price": filtered_df["ticket_price"],
        "Number of Speakers": filtered_df["number_of_speakers"],
        "Duration": filtered_df["duration_hours"],
        "Topic": filtered_df["topic"],
        "Sponsor": filtered_df["sponsor"],
        "Marketing Budget": filtered_df["marketing_budget"],
        "Social Media Promotion": filtered_df["social_media_promotion"].apply(lambda x: x == 1),
        "capacity": filtered_df["capacity"],
    })

    predictions = ml_service.predict_attendance(ml_candidates, log_predictions=True)
    model_info = ml_service.get_model_info()
    pred_vals = [p["predicted_attendance"] for p in predictions]
    max_pred = max(pred_vals) if pred_vals and max(pred_vals) > 0 else 5000.0
    min_pred = min(pred_vals) if pred_vals else 0.0

    scored_candidates = []
    for idx, (_, row) in enumerate(filtered_df.iterrows()):
        pred_item = predictions[idx]
        pred_attendance = pred_item["predicted_attendance"]
        similarity, reasons = calculate_event_similarity(row, cleaned_prefs)
        norm_attendance = (pred_attendance - min_pred) / (max_pred - min_pred + 1e-6)
        composite_score = round((0.7 * similarity) + (0.3 * norm_attendance), 4)

        if not reasons:
            reasons.append("Ranked by estimated popularity and ticket fit")

        scored_candidates.append({
            "event_id": int(row["event_id"]),
            "title": row["title"],
            "event_type": row["event_type"],
            "location": row["location"],
            "weather": row["weather"],
            "day_of_week": row["day_of_week"],
            "ticket_price": float(row["ticket_price"]),
            "number_of_speakers": int(row["number_of_speakers"]),
            "duration_hours": float(row["duration_hours"]),
            "topic": row["topic"],
            "sponsor": row["sponsor"],
            "marketing_budget": float(row["marketing_budget"]),
            "social_media_promotion": bool(row["social_media_promotion"]),
            "capacity": int(row["capacity"]),
            "registrations": int(row["registrations"] or 0),
            "event_date": row["event_date"],
            "recommendation_score": round(composite_score * 100, 1),
            "raw_score": composite_score,
            "similarity_score": round(similarity * 100, 1),
            "predicted_attendance": pred_attendance,
            "is_fallback": pred_item["is_fallback"],
            "model_version": pred_item["model_version"],
            "justification": reasons,
        })

    scored_candidates.sort(key=lambda x: x["raw_score"], reverse=True)
    top_candidates = scored_candidates[:top_k]

    try:
        with db_session() as (_conn, audit_cursor):
            audit_cursor.execute(
                """
                INSERT INTO recommendation_requests (user_id, preference_fields, model_version_id)
                VALUES (?, ?, ?)
                """,
                (user_id, json.dumps(cleaned_prefs), 1 if not model_info["is_fallback"] else None),
            )
            request_id = audit_cursor.lastrowid

            for c in top_candidates:
                audit_cursor.execute(
                    """
                    INSERT INTO recommendation_results (
                        request_id, event_id, recommendation_score, predicted_attendance, justification
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        request_id,
                        c["event_id"],
                        c["recommendation_score"],
                        c["predicted_attendance"],
                        json.dumps(c["justification"]),
                    ),
                )
    except Exception as e:
        print(f"[!] Warning: Failed to log recommendation request: {e}")

    return {
        "status": "success",
        "model_version": model_info["version_name"],
        "is_fallback": model_info["is_fallback"],
        "fallback_label": model_info.get("fallback_label"),
        "count": len(top_candidates),
        "total_matching": len(scored_candidates),
        "total_satisfying_constraints": len(scored_candidates),
        "location_counts": location_counts,
        "recommendations": top_candidates,
    }
