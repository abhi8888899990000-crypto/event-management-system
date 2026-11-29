import hashlib
import hmac
import uuid
from backend.config import RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET
from backend.database import db_session
from backend.services.qr_service import generate_qr_base64


def compute_razorpay_signature(order_id, payment_id, secret=RAZORPAY_KEY_SECRET):
    """Generate authentic Razorpay HMAC-SHA256 signature for order verification."""
    payload = f"{order_id}|{payment_id}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def create_razorpay_order(booking_id):
    """
    Create or retrieve a Razorpay Test Mode order for a pending booking.
    Amount is converted cleanly to paise (INR * 100).
    """
    with db_session() as (_conn, cursor):
        booking = cursor.execute(
            """
            SELECT b.*, e.title as event_title
            FROM bookings b
            JOIN events e ON b.event_id = e.event_id
            WHERE b.booking_id = ?
            """,
            (int(booking_id),),
        ).fetchone()

        if not booking:
            raise ValueError(f"Booking #{booking_id} not found.")
        if booking["status"] == "paid":
            raise ValueError(f"Booking #{booking_id} is already paid.")

        existing_pay = cursor.execute(
            "SELECT * FROM payments WHERE booking_id = ? AND status = 'created' ORDER BY payment_id DESC LIMIT 1",
            (int(booking_id),),
        ).fetchone()

        if existing_pay:
            return {
                "payment_id": existing_pay["payment_id"],
                "booking_id": booking["booking_id"],
                "order_id": existing_pay["gateway_order_id"],
                "amount": float(existing_pay["amount"]),
                "amount_paise": int(round(float(existing_pay["amount"]) * 100)),
                "currency": existing_pay["currency"],
                "key_id": RAZORPAY_KEY_ID,
                "mode": "razorpay_test",
                "event_title": booking["event_title"],
            }

        order_id = f"order_test_{uuid.uuid4().hex[:14]}"
        amount_inr = round(float(booking["total_amount"]), 2)
        cursor.execute(
            """
            INSERT INTO payments (booking_id, amount, currency, gateway_order_id, status)
            VALUES (?, ?, 'INR', ?, 'created')
            """,
            (booking["booking_id"], amount_inr, order_id),
        )
        pay_id = cursor.lastrowid

    return {
        "payment_id": pay_id,
        "booking_id": int(booking_id),
        "order_id": order_id,
        "amount": amount_inr,
        "amount_paise": int(round(amount_inr * 100)),
        "currency": "INR",
        "key_id": RAZORPAY_KEY_ID,
        "mode": "razorpay_test",
        "event_title": booking["event_title"],
    }


def _issue_tickets_for_paid_booking(cursor, booking):
    """Generate UUID ticket_code and cryptographic QR token passes upon verified payment."""
    existing_tickets = cursor.execute(
        "SELECT ticket_id, ticket_code, qr_token, status FROM tickets WHERE booking_id = ?",
        (booking["booking_id"],),
    ).fetchall()
    if existing_tickets:
        tickets = []
        for tr in existing_tickets:
            t = dict(tr)
            t["qr_image"] = generate_qr_base64(t["qr_token"])
            tickets.append(t)
        return tickets

    tickets = []
    event_id = booking["event_id"]
    qty = int(booking["quantity"] or 1)
    reserved_code = (booking["ticket_code"] or "").strip() if "ticket_code" in booking.keys() else ""
    if reserved_code and cursor.execute("SELECT 1 FROM tickets WHERE ticket_code = ?", (reserved_code,)).fetchone():
        reserved_code = ""
    for idx in range(qty):
        ticket_code = reserved_code if (idx == 0 and reserved_code) else f"EVT-{event_id}-{uuid.uuid4().hex[:10].upper()}"
        qr_token = f"QR-{uuid.uuid4().hex}"
        cursor.execute(
            """
            INSERT INTO tickets (booking_id, event_id, ticket_code, qr_token, status)
            VALUES (?, ?, ?, ?, 'valid')
            """,
            (booking["booking_id"], event_id, ticket_code, qr_token),
        )
        t_id = cursor.lastrowid
        tickets.append({
            "ticket_id": t_id,
            "ticket_code": ticket_code,
            "qr_token": qr_token,
            "qr_image": generate_qr_base64(qr_token),
            "status": "valid",
        })

    primary_code = tickets[0]["ticket_code"]
    cursor.execute(
        "UPDATE bookings SET ticket_code = ? WHERE booking_id = ?",
        (primary_code, booking["booking_id"]),
    )
    return tickets


def verify_razorpay_payment(booking_id, gateway_order_id, gateway_payment_id, gateway_signature):
    """
    Verify Razorpay HMAC-SHA256 payment signature, mark payment + booking paid,
    increment event bookings/revenue, and issue QR ticket passes.
    """
    if not gateway_order_id or not gateway_payment_id or not gateway_signature:
        raise ValueError("gateway_order_id, gateway_payment_id, and gateway_signature are required.")

    expected_sig = compute_razorpay_signature(gateway_order_id, gateway_payment_id)
    if not hmac.compare_digest(expected_sig, str(gateway_signature).strip()):
        with db_session() as (_conn, cursor):
            cursor.execute(
                "UPDATE payments SET status = 'failed', updated_at = CURRENT_TIMESTAMP WHERE booking_id = ? AND gateway_order_id = ?",
                (int(booking_id), gateway_order_id),
            )
        raise ValueError("Invalid Razorpay payment signature.")

    with db_session() as (_conn, cursor):
        payment_row = cursor.execute(
            "SELECT * FROM payments WHERE booking_id = ? AND gateway_order_id = ?",
            (int(booking_id), gateway_order_id),
        ).fetchone()
        if not payment_row:
            raise ValueError(f"Payment order '{gateway_order_id}' not found for booking #{booking_id}.")

        booking = cursor.execute(
            """
            SELECT b.*, e.title as event_title, e.capacity, e.registrations
            FROM bookings b
            JOIN events e ON b.event_id = e.event_id
            WHERE b.booking_id = ?
            """,
            (int(booking_id),),
        ).fetchone()
        if not booking:
            raise ValueError(f"Booking #{booking_id} not found.")

        was_already_paid = booking["status"] == "paid"
        if not was_already_paid:
            cap = int(booking["capacity"] or 0)
            reg = int(booking["registrations"] or 0)
            qty = int(booking["quantity"] or 1)
            if cap > 0 and reg + qty > cap:
                raise ValueError(f"Event sold out while completing payment. Remaining seats: {max(0, cap - reg)}.")

            cursor.execute(
                """
                UPDATE payments
                SET status = 'paid', gateway_payment_id = ?, gateway_signature = ?, updated_at = CURRENT_TIMESTAMP
                WHERE payment_id = ?
                """,
                (gateway_payment_id, gateway_signature, payment_row["payment_id"]),
            )
            cursor.execute(
                "UPDATE bookings SET status = 'paid' WHERE booking_id = ?",
                (booking["booking_id"],),
            )
            cursor.execute(
                """
                UPDATE events
                SET registrations = registrations + ?, revenue = revenue + ?
                WHERE event_id = ?
                """,
                (qty, float(booking["total_amount"]), booking["event_id"]),
            )

        tickets = _issue_tickets_for_paid_booking(cursor, booking)

    return {
        "success": True,
        "booking_id": int(booking_id),
        "event_id": booking["event_id"],
        "event_title": booking["event_title"],
        "quantity": int(booking["quantity"]),
        "total_amount": float(booking["total_amount"]),
        "status": "paid",
        "gateway_order_id": gateway_order_id,
        "gateway_payment_id": gateway_payment_id,
        "ticket_code": tickets[0]["ticket_code"] if tickets else None,
        "tickets": tickets,
    }


def complete_test_mode_checkout(booking_id, gateway_order_id, simulate_success=True):
    """
    Server-side Razorpay Test Mode checkout helper (used by the UI test payment drawer
    so secret signing never happens in browser JavaScript).
    """
    if not simulate_success:
        with db_session() as (_conn, cursor):
            cursor.execute(
                "UPDATE payments SET status = 'failed', updated_at = CURRENT_TIMESTAMP WHERE booking_id = ? AND gateway_order_id = ?",
                (int(booking_id), gateway_order_id),
            )
            cursor.execute(
                "UPDATE bookings SET status = 'failed' WHERE booking_id = ? AND status = 'pending_payment'",
                (int(booking_id),),
            )
        return {"success": False, "status": "failed", "error": "Test payment cancelled or failed."}

    pay_id = f"pay_test_{uuid.uuid4().hex[:14]}"
    sig = compute_razorpay_signature(gateway_order_id, pay_id)
    return verify_razorpay_payment(booking_id, gateway_order_id, pay_id, sig)
