import uuid
from backend.database import db_session
from backend.services.payment_service import create_razorpay_order
from backend.services.qr_service import generate_qr_base64


def create_booking(user_id, event_id, quantity=1):
    """
    Create a booking in 'pending_payment' state alongside a Razorpay Test Mode order.
    Tickets & registration revenue finalize once payment verification succeeds.
    """
    quantity = int(quantity)
    if quantity <= 0:
        raise ValueError("Quantity must be at least 1")

    with db_session() as (_conn, cursor):
        event = cursor.execute("SELECT * FROM events WHERE event_id = ?", (int(event_id),)).fetchone()
        if not event:
            raise ValueError(f"Event #{event_id} not found.")

        capacity = int(event["capacity"] or 0)
        registrations = int(event["registrations"] or 0)
        remaining = capacity - registrations
        if capacity > 0 and quantity > remaining:
            raise ValueError(
                f"Insufficient capacity for event #{event_id}. Requested {quantity}, remaining seats: {max(0, remaining)}."
            )

        ticket_price = float(event["ticket_price"])
        total_amount = round(ticket_price * quantity, 2)
        pending_code = f"EVT-{event_id}-{uuid.uuid4().hex[:10].upper()}"

        cursor.execute(
            """
            INSERT INTO bookings (user_id, event_id, quantity, total_amount, ticket_code, status, checked_in)
            VALUES (?, ?, ?, ?, ?, 'pending_payment', 0)
            """,
            (int(user_id), int(event_id), quantity, total_amount, pending_code),
        )
        booking_id = cursor.lastrowid

    razorpay_order = create_razorpay_order(booking_id)

    return {
        "booking_id": booking_id,
        "event_id": int(event_id),
        "event_title": event["title"],
        "quantity": quantity,
        "total_amount": total_amount,
        "ticket_code": pending_code,
        "status": "pending_payment",
        "razorpay_order": razorpay_order,
    }


def get_user_bookings(user_id):
    with db_session() as (_conn, cursor):
        booking_rows = cursor.execute(
            """
            SELECT
                b.booking_id, b.event_id, b.quantity, b.total_amount, b.ticket_code,
                b.status as booking_status, b.checked_in, b.booked_at,
                e.title as event_title, e.event_date, e.location, e.ticket_price,
                p.gateway_order_id, p.gateway_payment_id, p.status as payment_status
            FROM bookings b
            JOIN events e ON b.event_id = e.event_id
            LEFT JOIN payments p ON p.payment_id = (
                SELECT p2.payment_id FROM payments p2 WHERE p2.booking_id = b.booking_id ORDER BY p2.payment_id DESC LIMIT 1
            )
            WHERE b.user_id = ?
            ORDER BY b.booked_at DESC, b.booking_id DESC
            """,
            (int(user_id),),
        ).fetchall()

        bookings = []
        for br in booking_rows:
            b_dict = dict(br)
            ticket_rows = cursor.execute(
                "SELECT ticket_id, ticket_code, qr_token, status FROM tickets WHERE booking_id = ?",
                (b_dict["booking_id"],),
            ).fetchall()
            tickets = []
            for tr in ticket_rows:
                t = dict(tr)
                t["qr_image"] = generate_qr_base64(t["qr_token"])
                tickets.append(t)
            b_dict["tickets"] = tickets
            bookings.append(b_dict)

    return bookings
