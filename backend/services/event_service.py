import os
import random
from datetime import datetime, timedelta
import pandas as pd
from backend.config import DATASET_PATH
from backend.database import db_session
from backend.ml.pipeline import ml_service
from backend.ml.preprocessor import NumericValidationError, parse_duration, validate_numeric_input


def normalize_dataset_ticket_price(raw_price):
    """Map raw CSV prices cleanly to rounded retail tiers (199, 299, 399)."""
    p = float(raw_price or 0.0)
    if p < 65.0:
        return 199.0
    if p < 130.0:
        return 299.0
    return 399.0


def _predict_single_event_attendance(payload, event_id=None, log_predictions=False):
    df = pd.DataFrame([{
        **({"event_id": event_id} if event_id is not None else {}),
        "Event Type": payload["event_type"],
        "Location": payload["location"],
        "Weather": payload["weather"],
        "Day of Week": payload["day_of_week"],
        "Ticket Price": payload["ticket_price"],
        "Number of Speakers": payload["number_of_speakers"],
        "Duration": payload["duration_hours"],
        "Topic": payload["topic"],
        "Sponsor": payload["sponsor"],
        "Marketing Budget": payload["marketing_budget"],
        "Social Media Promotion": bool(payload["social_media_promotion"]),
        "capacity": payload.get("capacity"),
    }])
    preds = ml_service.predict_attendance(df, log_predictions=log_predictions)
    return preds[0]["predicted_attendance"] if preds else None


def seed_events_if_empty(limit=100):
    """
    Seed initial operational events from CSV if empty, including estimated attendance.
    """
    with db_session() as (_conn, cursor):
        count = cursor.execute("SELECT COUNT(*) as count FROM events").fetchone()["count"]
        if count > 0:
            return count

    if not os.path.exists(DATASET_PATH):
        return 0

    print(f"[*] Seeding database with {limit} events from CSV...")
    df = pd.read_csv(DATASET_PATH, nrows=limit)

    event_titles = [
        "Global AI Summit", "Tech Innovation Expo", "Cyber Security Conclave",
        "Cloud & DevOps Workshop", "Music Fusion Night", "Indie Rock Festival",
        "Digital Creators Fest", "Startup Launchpad", "International Art Gala",
        "Data Science & Analytics Meetup", "Modern Web Dev Bootcamp",
        "Autonomous Robotics Conference", "Biotech & Healthcare Symposium",
        "Eco-Tech Green Summit", "Game Dev & Metaverse Expo",
    ]
    base_date = datetime.now() + timedelta(days=2)
    capacities = [random.choice([500, 1000, 2000, 3500, 5000]) for _ in range(len(df))]
    df["capacity"] = capacities
    df["Ticket Price"] = df["Ticket Price"].apply(normalize_dataset_ticket_price)

    preds = ml_service.predict_attendance(df, log_predictions=False)

    with db_session() as (_conn, cursor):
        for i, row in df.iterrows():
            title = f"{row['Event Type']} - {row['Topic']} Experience" if i >= len(event_titles) else event_titles[i]
            ev_date = (base_date + timedelta(days=random.randint(1, 45))).strftime("%Y-%m-%d %H:%M")
            pred_val = preds[i]["predicted_attendance"] if i < len(preds) else float(row["Previous Attendance"])

            cursor.execute(
                """
                INSERT INTO events (
                    organizer_id, source, title, event_type, location, weather, day_of_week,
                    ticket_price, number_of_speakers, duration_hours,
                    topic, sponsor, marketing_budget, social_media_promotion,
                    previous_attendance, predicted_attendance, capacity, registrations,
                    attendance, cancellations, revenue, event_date
                ) VALUES (?, 'dataset', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    None,
                    title,
                    str(row["Event Type"]),
                    str(row["Location"]),
                    str(row["Weather"]),
                    str(row["Day of Week"]),
                    float(normalize_dataset_ticket_price(row["Ticket Price"])),
                    int(row["Number of Speakers"]),
                    parse_duration(row["Duration"]),
                    str(row["Topic"]),
                    "Yes" if str(row["Sponsor"]).lower() in ["true", "1", "yes"] else "No",
                    round(float(row["Marketing Budget"]), 2),
                    1 if str(row["Social Media Promotion"]).lower() in ["true", "1", "yes"] else 0,
                    int(row["Previous Attendance"]),
                    round(float(pred_val), 1),
                    capacities[i],
                    0,
                    0,
                    0,
                    0.0,
                    ev_date,
                ),
            )
        new_count = cursor.execute("SELECT COUNT(*) as count FROM events").fetchone()["count"]

    print(f"[+] Successfully seeded {new_count} events.")
    return new_count


def get_all_events(limit=50, offset=0, search=None, event_type=None, location=None, organizer_id=None, source=None):
    with db_session() as (_conn, cursor):
        query = "SELECT * FROM events WHERE 1=1"
        params = []

        if organizer_id is not None:
            query += " AND organizer_id = ?"
            params.append(int(organizer_id))

        if source is not None:
            query += " AND source = ?"
            params.append(str(source))

        if search:
            query += " AND (LOWER(title) LIKE LOWER(?) OR LOWER(topic) LIKE LOWER(?) OR LOWER(location) LIKE LOWER(?))"
            wildcard = f"%{search}%"
            params.extend([wildcard, wildcard, wildcard])

        if event_type and event_type.lower() != "all":
            query += " AND LOWER(event_type) = LOWER(?)"
            params.append(event_type)

        if location and location.lower() != "all":
            query += " AND LOWER(location) = LOWER(?)"
            params.append(location)

        query += " ORDER BY event_id DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        rows = cursor.execute(query, params).fetchall()
        return [dict(r) for r in rows]


def get_event_by_id(event_id):
    with db_session() as (_conn, cursor):
        row = cursor.execute("SELECT * FROM events WHERE event_id = ?", (event_id,)).fetchone()
        return dict(row) if row else None


def validate_event_payload(data):
    """Validate event creation / prediction payload, rejecting text in numeric fields."""
    title = str(data.get("title", "Untitled Event") or "").strip() or "Untitled Event"
    ticket_price = validate_numeric_input("ticket_price", data.get("ticket_price", 0.0), allow_none=False, min_val=0.0)
    speakers = int(validate_numeric_input("number_of_speakers", data.get("number_of_speakers", 1), allow_none=False, min_val=1.0))
    duration = validate_numeric_input("duration_hours", data.get("duration_hours", 2.0), allow_none=False, min_val=0.5)
    capacity = int(validate_numeric_input("capacity", data.get("capacity", 500), allow_none=False, min_val=1.0))
    budget = validate_numeric_input("marketing_budget", data.get("marketing_budget", 0.0), allow_none=False, min_val=0.0)

    smp_raw = data.get("social_media_promotion", 1)
    smp_val = 1 if str(smp_raw).strip().lower() in ["1", "true", "yes"] or smp_raw is True else 0
    sponsor_raw = str(data.get("sponsor", "Yes")).strip().lower()
    sponsor_val = "Yes" if sponsor_raw in ["yes", "true", "1"] else "No"

    return {
        "title": title,
        "event_type": str(data.get("event_type", "Conference") or "Conference").strip(),
        "location": str(data.get("location", "Lagos") or "Lagos").strip(),
        "weather": str(data.get("weather", "Sunny") or "Sunny").strip(),
        "day_of_week": str(data.get("day_of_week", "Saturday") or "Saturday").strip(),
        "ticket_price": float(round(ticket_price)),
        "number_of_speakers": speakers,
        "duration_hours": round(duration, 2),
        "topic": str(data.get("topic", "Technology") or "Technology").strip(),
        "sponsor": sponsor_val,
        "marketing_budget": round(budget, 2),
        "social_media_promotion": smp_val,
        "previous_attendance": int(validate_numeric_input("previous_attendance", data.get("previous_attendance", 0), allow_none=False, min_val=0.0)),
        "capacity": capacity,
        "event_date": str(data.get("event_date") or (datetime.now() + timedelta(days=14)).strftime("%Y-%m-%d %H:%M")).strip(),
    }


def create_event(data, organizer_id=None):
    cleaned = validate_event_payload(data)
    predicted = _predict_single_event_attendance(cleaned, event_id=None, log_predictions=False)

    with db_session() as (_conn, cursor):
        cursor.execute(
            """
            INSERT INTO events (
                organizer_id, source, title, event_type, location, weather, day_of_week,
                ticket_price, number_of_speakers, duration_hours,
                topic, sponsor, marketing_budget, social_media_promotion,
                previous_attendance, predicted_attendance, capacity,
                registrations, attendance, cancellations, revenue, event_date
            ) VALUES (?, 'organizer', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0, 0.0, ?)
            """,
            (
                organizer_id,
                cleaned["title"],
                cleaned["event_type"],
                cleaned["location"],
                cleaned["weather"],
                cleaned["day_of_week"],
                cleaned["ticket_price"],
                cleaned["number_of_speakers"],
                cleaned["duration_hours"],
                cleaned["topic"],
                cleaned["sponsor"],
                cleaned["marketing_budget"],
                cleaned["social_media_promotion"],
                cleaned["previous_attendance"],
                round(float(predicted), 1) if predicted is not None else None,
                cleaned["capacity"],
                cleaned["event_date"],
            ),
        )
        event_id = cursor.lastrowid

    # Record prediction audit row for newly created event
    if event_id:
        _predict_single_event_attendance(cleaned, event_id=event_id, log_predictions=True)

    return get_event_by_id(event_id)


def update_event(event_id, data):
    numeric_validators = {
        "ticket_price": ("ticket_price", 0.0, float),
        "number_of_speakers": ("number_of_speakers", 1.0, int),
        "duration_hours": ("duration_hours", 0.5, float),
        "capacity": ("capacity", 1.0, int),
        "marketing_budget": ("marketing_budget", 0.0, float),
    }
    updatable = [
        "title", "event_type", "location", "weather", "day_of_week",
        "ticket_price", "number_of_speakers", "duration_hours",
        "topic", "sponsor", "marketing_budget", "social_media_promotion",
        "capacity", "event_date",
    ]

    fields = []
    values = []
    for f in updatable:
        if f in data:
            val = data[f]
            if f in numeric_validators:
                fname, min_v, caster = numeric_validators[f]
                val = caster(validate_numeric_input(fname, val, allow_none=False, min_val=min_v))
            fields.append(f"{f} = ?")
            values.append(val)

    if not fields:
        return get_event_by_id(event_id)

    values.append(event_id)
    with db_session() as (_conn, cursor):
        cursor.execute(f"UPDATE events SET {', '.join(fields)} WHERE event_id = ?", values)

    updated = get_event_by_id(event_id)
    if updated and ml_service.is_model_available:
        recomputed = _predict_single_event_attendance(updated, event_id=None, log_predictions=False)
        if recomputed is not None:
            with db_session() as (_conn, cursor):
                cursor.execute(
                    "UPDATE events SET predicted_attendance = ? WHERE event_id = ?",
                    (round(float(recomputed), 1), event_id),
                )
            updated["predicted_attendance"] = round(float(recomputed), 1)
    return updated


def recalibrate_stored_predictions(only_over_capacity=False):
    """Recalculate stored events.predicted_attendance using current ML service and capacity."""
    if not ml_service.is_model_available:
        return 0

    where_clause = "WHERE capacity > 0 AND (predicted_attendance IS NULL OR predicted_attendance > capacity)" if only_over_capacity else "WHERE capacity > 0"
    with db_session() as (_conn, cursor):
        rows = cursor.execute(
            f"""
            SELECT event_id, event_type, location, weather, day_of_week,
                   ticket_price, number_of_speakers, duration_hours, topic,
                   sponsor, marketing_budget, social_media_promotion, capacity
            FROM events
            {where_clause}
            """
        ).fetchall()

    if not rows:
        return 0

    df = pd.DataFrame([
        {
            "Event Type": r["event_type"],
            "Location": r["location"],
            "Weather": r["weather"],
            "Day of Week": r["day_of_week"],
            "Ticket Price": r["ticket_price"],
            "Number of Speakers": r["number_of_speakers"],
            "Duration": r["duration_hours"],
            "Topic": r["topic"],
            "Sponsor": r["sponsor"],
            "Marketing Budget": r["marketing_budget"],
            "Social Media Promotion": bool(r["social_media_promotion"]),
            "capacity": r["capacity"],
        }
        for r in rows
    ])
    preds = ml_service.predict_attendance(df, log_predictions=False)

    with db_session() as (_conn, cursor):
        for r, pred in zip(rows, preds):
            cursor.execute(
                "UPDATE events SET predicted_attendance = ? WHERE event_id = ?",
                (round(float(pred["predicted_attendance"]), 1), int(r["event_id"])),
            )
    return len(rows)


def recalibrate_over_capacity_predictions():
    """Startup guard fixing any legacy stored event predictions that exceed venue capacity."""
    return recalibrate_stored_predictions(only_over_capacity=True)


def normalize_existing_dataset_ticket_prices():
    """Upgrade legacy decimal dataset ticket prices in SQLite/Postgres cleanly to 199, 299, or 399."""
    with db_session() as (_conn, cursor):
        cursor.execute(
            """
            UPDATE events
            SET ticket_price = CASE
                WHEN ticket_price < 65 THEN 199.0
                WHEN ticket_price < 130 THEN 299.0
                ELSE 399.0
            END
            WHERE source = 'dataset'
              AND ticket_price NOT IN (199.0, 299.0, 399.0)
            """
        )
        return int(cursor.rowcount or 0)


def delete_event(event_id):
    with db_session() as (_conn, cursor):
        cursor.execute("DELETE FROM events WHERE event_id = ?", (event_id,))
        return cursor.rowcount > 0
