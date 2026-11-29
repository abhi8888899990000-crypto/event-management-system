import base64
import io
from datetime import datetime
import qrcode
from backend.database import db_session


def generate_qr_base64(data_string):
    """Generates a high-contrast QR code PNG encoded as a base64 data URI."""
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=2,
    )
    qr.add_data(data_string)
    qr.make(fit=True)

    img = qr.make_image(fill_color="#0F172A", back_color="#FFFFFF")
    buffered = io.BytesIO()
    img.save(buffered, format="PNG")
    img_str = base64.b64encode(buffered.getvalue()).decode("utf-8")
    return f"data:image/png;base64,{img_str}"


def get_ticket_event_owner(qr_token):
    """Look up the event owner for a ticket/QR token before gate check-in."""
    token_str = str(qr_token).strip() if qr_token is not None else ""
    if not token_str:
        return None
    with db_session() as (_conn, cursor):
        row = cursor.execute(
            """
            SELECT t.ticket_id, e.event_id, e.organizer_id, e.source
            FROM tickets t
            JOIN bookings b ON t.booking_id = b.booking_id
            JOIN events e ON t.event_id = e.event_id
            WHERE t.qr_token = ? OR t.ticket_code = ? OR b.ticket_code = ?
            LIMIT 1
            """,
            (token_str, token_str, token_str),
        ).fetchone()
    return dict(row) if row else None


def verify_and_checkin_ticket(qr_token, checkin_by="Main Gate Scanner"):
    """
    Plan Step 6 Check-in: Verify the ticket is:
    1. Valid (exists in DB)
    2. Paid (booking status is 'paid')
    3. Unused (not already checked_in or cancelled)
    Then marks checked_in and increments event attendance.
    """
    token_str = str(qr_token).strip() if qr_token is not None else ""
    if not token_str:
        return {
            "success": False,
            "error_code": "INVALID_TOKEN",
            "message": "Invalid QR code or ticket code not found.",
        }

    with db_session() as (_conn, cursor):
        record = cursor.execute(
            """
            SELECT
                t.ticket_id, t.ticket_code, t.qr_token, t.status as ticket_status,
                b.booking_id, b.quantity as booking_quantity, b.checked_in as booking_checked_in,
                b.status as booking_status,
                e.event_id, e.title as event_title, e.event_date, e.location,
                u.user_id, u.name as attendee_name, u.email as attendee_email,
                a.checked_in_at
            FROM tickets t
            JOIN bookings b ON t.booking_id = b.booking_id
            JOIN events e ON t.event_id = e.event_id
            JOIN users u ON b.user_id = u.user_id
            LEFT JOIN attendance a ON t.ticket_id = a.ticket_id
            WHERE t.qr_token = ? OR t.ticket_code = ? OR b.ticket_code = ?
            ORDER BY t.ticket_id ASC
            LIMIT 1
            """,
            (token_str, token_str, token_str),
        ).fetchone()

        if not record:
            return {
                "success": False,
                "error_code": "INVALID_TOKEN",
                "message": "Invalid QR code or ticket code not found in system.",
            }

        ticket_data = dict(record)

        if ticket_data["booking_status"] != "paid":
            return {
                "success": False,
                "error_code": "UNPAID_TICKET",
                "message": f"Ticket {ticket_data['ticket_code']} payment status is '{ticket_data['booking_status']}'. Only paid tickets can enter.",
                "ticket": ticket_data,
            }

        if ticket_data["ticket_status"] == "checked_in" or int(ticket_data["booking_checked_in"] or 0) > 0:
            checked_at_note = f" at {ticket_data['checked_in_at']}" if ticket_data.get("checked_in_at") else ""
            return {
                "success": False,
                "error_code": "ALREADY_CHECKED_IN",
                "message": f"Ticket {ticket_data['ticket_code']} was already checked in{checked_at_note}.",
                "ticket": ticket_data,
            }

        if ticket_data["ticket_status"] == "cancelled":
            return {
                "success": False,
                "error_code": "CANCELLED_TICKET",
                "message": "This ticket has been cancelled.",
                "ticket": ticket_data,
            }

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        booking_ticket_rows = cursor.execute(
            "SELECT ticket_id FROM tickets WHERE booking_id = ? AND status = 'valid'",
            (ticket_data["booking_id"],),
        ).fetchall()
        ticket_ids = [r["ticket_id"] for r in booking_ticket_rows] or [ticket_data["ticket_id"]]

        for tid in ticket_ids:
            cursor.execute("UPDATE tickets SET status = 'checked_in' WHERE ticket_id = ?", (tid,))
            cursor.execute(
                """
                INSERT OR IGNORE INTO attendance (ticket_id, event_id, checked_in_at, checkin_by)
                VALUES (?, ?, ?, ?)
                """,
                (tid, ticket_data["event_id"], now_str, checkin_by),
            )

        seats_checked_in = int(ticket_data["booking_quantity"] or len(ticket_ids) or 1)
        cursor.execute("UPDATE bookings SET checked_in = 1 WHERE booking_id = ?", (ticket_data["booking_id"],))
        cursor.execute(
            "UPDATE events SET attendance = attendance + ? WHERE event_id = ?",
            (seats_checked_in, ticket_data["event_id"]),
        )

    ticket_data["ticket_status"] = "checked_in"
    ticket_data["checked_in_at"] = now_str
    ticket_data["checkin_by"] = checkin_by
    ticket_data["quantity"] = seats_checked_in

    member_word = "member" if seats_checked_in == 1 else "members"
    return {
        "success": True,
        "message": f"Verified & Checked in: {ticket_data['attendee_name']} ({seats_checked_in} {member_word} - {ticket_data['event_title']})",
        "ticket": ticket_data,
    }
