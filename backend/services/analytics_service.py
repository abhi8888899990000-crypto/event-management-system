"""Organizer-scoped analytics metrics, benchmark chart, bookings, and predictions (Tasks D & F)."""
from backend.database import db_session


def get_overview_metrics(organizer_id):
    """Return strict organizer-scoped KPIs using Task D queries (no dataset bleed)."""
    org_id = int(organizer_id)
    with db_session() as (_conn, cursor):
        total_events = cursor.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM events
            WHERE organizer_id = ? AND source = 'organizer'
            """,
            (org_id,),
        ).fetchone()["cnt"]

        paid_row = cursor.execute(
            """
            SELECT
                COUNT(*) AS paid_bookings,
                COALESCE(SUM(b.quantity), 0) AS paid_seats,
                COALESCE(SUM(CASE WHEN b.checked_in > 0 THEN b.quantity ELSE 0 END), 0) AS checked_in_members,
                ROUND(
                    100.0 * COALESCE(SUM(CASE WHEN b.checked_in > 0 THEN b.quantity ELSE 0 END), 0) / NULLIF(COALESCE(SUM(b.quantity), 0), 0),
                    1
                ) AS turnout_pct
            FROM bookings b
            JOIN events e ON e.event_id = b.event_id
            WHERE e.organizer_id = ? AND e.source = 'organizer' AND b.status = 'paid'
            """,
            (org_id,),
        ).fetchone()

        rev_row = cursor.execute(
            """
            SELECT COALESCE(SUM(p.amount), 0.0) AS total_revenue
            FROM payments p
            JOIN bookings b ON b.booking_id = p.booking_id
            JOIN events e ON e.event_id = b.event_id
            WHERE e.organizer_id = ? AND e.source = 'organizer' AND p.status IN ('paid', 'success')
            """,
            (org_id,),
        ).fetchone()

        pred_count = cursor.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM predictions p
            JOIN events e ON e.event_id = p.event_id
            WHERE e.organizer_id = ? AND e.source = 'organizer'
            """,
            (org_id,),
        ).fetchone()["cnt"]

        avg_row = cursor.execute(
            """
            SELECT
                COALESCE(AVG(ticket_price), 0.0) AS avg_ticket_price,
                COALESCE(AVG(predicted_attendance), 0.0) AS avg_predicted
            FROM events
            WHERE organizer_id = ? AND source = 'organizer'
            """,
            (org_id,),
        ).fetchone()

    paid_bookings = int(paid_row["paid_bookings"] or 0)
    paid_seats = int(paid_row["paid_seats"] or 0)
    checked_in = int(paid_row["checked_in_members"] or 0)
    turnout_pct = float(paid_row["turnout_pct"] or 0.0)
    total_revenue = round(float(rev_row["total_revenue"] or 0.0), 2)

    return {
        "organizer_id": org_id,
        "total_events": int(total_events or 0),
        "total_registrations": paid_seats,
        "total_bookings": paid_bookings,
        "total_attendance": checked_in,
        "total_revenue": total_revenue,
        "avg_ticket_price": round(float(avg_row["avg_ticket_price"] or 0.0), 2),
        "avg_predicted_attendance": round(float(avg_row["avg_predicted"] or 0.0), 1),
        "total_predictions": int(pred_count or 0),
        "attendance_conversion_rate": turnout_pct,
    }


def get_attribute_distributions(organizer_id):
    """
    Return organizer-scoped event performance charts & table, plus
    dataset-only historical benchmark by normalized event_type.
    """
    org_id = int(organizer_id)
    with db_session() as (_conn, cursor):
        event_rows = cursor.execute(
            """
            SELECT
                e.event_id,
                e.title,
                e.location,
                e.capacity,
                e.predicted_attendance,
                e.previous_attendance,
                COALESCE(b_agg.paid_bookings, 0) AS paid_bookings,
                COALESCE(b_agg.paid_seats, 0) AS registrations,
                COALESCE(b_agg.checked_in_count, 0) AS actual_attendance,
                ROUND(COALESCE(p_agg.revenue_inr, 0.0), 2) AS revenue
            FROM events e
            LEFT JOIN (
                SELECT
                    b.event_id,
                    COUNT(*) AS paid_bookings,
                    COALESCE(SUM(b.quantity), 0) AS paid_seats,
                    COALESCE(SUM(CASE WHEN b.checked_in > 0 THEN b.quantity ELSE 0 END), 0) AS checked_in_count
                FROM bookings b
                WHERE b.status = 'paid'
                GROUP BY b.event_id
            ) b_agg ON b_agg.event_id = e.event_id
            LEFT JOIN (
                SELECT
                    b.event_id,
                    COALESCE(SUM(p.amount), 0.0) AS revenue_inr
                FROM payments p
                JOIN bookings b ON b.booking_id = p.booking_id
                WHERE p.status IN ('paid', 'success')
                GROUP BY b.event_id
            ) p_agg ON p_agg.event_id = e.event_id
            WHERE e.organizer_id = ? AND e.source = 'organizer'
            ORDER BY registrations DESC, revenue DESC, e.event_id DESC
            LIMIT 50
            """,
            (org_id,),
        ).fetchall()

        by_event_performance = [
            {
                "event_id": int(r["event_id"]),
                "title": str(r["title"]),
                "location": str(r["location"]),
                "capacity": int(r["capacity"] or 0),
                "paid_bookings": int(r["paid_bookings"] or 0),
                "registrations": int(r["registrations"] or 0),
                "revenue": round(float(r["revenue"] or 0.0), 2),
                "predicted_attendance": round(
                    float(r["predicted_attendance"]) if r["predicted_attendance"] is not None else float(r["previous_attendance"] or 0),
                    1,
                ),
                "actual_attendance": int(r["actual_attendance"] or 0),
            }
            for r in event_rows
        ]

        # Benchmark chart fed strictly from dataset rows (never organizer's test events),
        # normalized by TRIM + LOWER event_type and LEFT JOINed with organizer's type predictions.
        benchmark_rows = cursor.execute(
            """
            SELECT
                ds.event_type AS event_type,
                ds.cnt AS count,
                ds.avg_turnout AS avg_attendance,
                org.avg_predicted AS organizer_avg_predicted
            FROM (
                SELECT
                    LOWER(TRIM(event_type)) AS type_key,
                    MAX(TRIM(event_type)) AS event_type,
                    COUNT(*) AS cnt,
                    ROUND(AVG(previous_attendance)) AS avg_turnout
                FROM events
                WHERE source = 'dataset'
                GROUP BY LOWER(TRIM(event_type))
            ) ds
            LEFT JOIN (
                SELECT
                    LOWER(TRIM(event_type)) AS type_key,
                    ROUND(AVG(predicted_attendance)) AS avg_predicted
                FROM events
                WHERE organizer_id = ? AND source = 'organizer'
                GROUP BY LOWER(TRIM(event_type))
            ) org ON org.type_key = ds.type_key
            ORDER BY ds.avg_turnout DESC
            """,
            (org_id,),
        ).fetchall()

        dataset_benchmark = [
            {
                "event_type": str(r["event_type"]),
                "count": int(r["count"] or 0),
                "avg_attendance": int(r["avg_attendance"] or 0),
                "organizer_avg_predicted": float(r["organizer_avg_predicted"]) if r["organizer_avg_predicted"] is not None else None,
            }
            for r in benchmark_rows
        ]

    return {
        "by_event_performance": by_event_performance,
        "dataset_benchmark": dataset_benchmark,
        "by_event_type": dataset_benchmark,
    }


def get_organizer_event_bookings(event_id):
    """Fetch booking & payment details for a single organizer-owned event."""
    with db_session() as (_conn, cursor):
        rows = cursor.execute(
            """
            SELECT
                b.booking_id, b.user_id, b.event_id, b.quantity, b.total_amount,
                b.ticket_code, b.status AS booking_status, b.checked_in, b.booked_at,
                u.name AS attendee_name, u.email AS attendee_email,
                p.amount AS paid_amount, p.status AS payment_status
            FROM bookings b
            JOIN users u ON u.user_id = b.user_id
            LEFT JOIN payments p ON p.payment_id = (
                SELECT p2.payment_id FROM payments p2 WHERE p2.booking_id = b.booking_id ORDER BY p2.payment_id DESC LIMIT 1
            )
            WHERE b.event_id = ?
            ORDER BY b.booking_id DESC
            """,
            (int(event_id),),
        ).fetchall()
    return [dict(r) for r in rows]


def get_recent_predictions(organizer_id, limit=20):
    """Return latest predictions strictly scoped to logged-in organizer's events."""
    with db_session() as (_conn, cursor):
        rows = cursor.execute(
            """
            SELECT
                p.prediction_id, p.event_id, p.model_version_name, p.timestamp,
                p.predicted_value, p.corrected_value,
                e.title AS event_title, e.event_type, e.location,
                e.attendance AS actual_attendance, e.capacity
            FROM predictions p
            JOIN events e ON p.event_id = e.event_id
            WHERE e.organizer_id = ? AND e.source = 'organizer'
            ORDER BY p.prediction_id DESC
            LIMIT ?
            """,
            (int(organizer_id), int(limit)),
        ).fetchall()
    return [dict(r) for r in rows]


def get_prediction_with_owner(prediction_id):
    with db_session() as (_conn, cursor):
        row = cursor.execute(
            """
            SELECT
                p.prediction_id, p.event_id, p.predicted_value, p.corrected_value,
                e.organizer_id, e.source, e.title AS event_title
            FROM predictions p
            JOIN events e ON e.event_id = p.event_id
            WHERE p.prediction_id = ?
            """,
            (int(prediction_id),),
        ).fetchone()
    return dict(row) if row else None


def record_corrected_prediction(prediction_id, corrected_value):
    val = float(corrected_value)
    with db_session() as (_conn, cursor):
        cursor.execute(
            "UPDATE predictions SET corrected_value = ? WHERE prediction_id = ?",
            (val, int(prediction_id)),
        )
        return cursor.rowcount > 0
