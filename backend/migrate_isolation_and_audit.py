"""Idempotent migration for Organizer Data Isolation & Append-Only Audit Log (Tasks A, B & F)."""
from datetime import datetime
import os
import shutil
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import backend.database as database
from backend.config import DB_PATH


def backup_database_file(db_path=DB_PATH):
    """Create a timestamped backup copy of the SQLite database file if it exists."""
    if not os.path.exists(db_path):
        return None
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = f"{db_path}.bak_{stamp}"
    shutil.copy2(db_path, backup_path)
    return backup_path


def migrate_database(db_path=DB_PATH, create_backup=True, seeded_cutoff_id=120):
    """
    Safely migrate schema and separate seeded dataset rows from organizer events.
    Safe to run repeatedly without dropping or rewriting organizer-created data.
    """
    backup_path = backup_database_file(db_path) if create_backup else None

    orig_path = database.DB_PATH
    database.DB_PATH = db_path
    try:
        database.init_db()
        with database.db_session() as (_conn, cursor):
            # Task A: Separate dataset rows (initial CSV seed rows) from organizer-created events
            cursor.execute(
                """
                UPDATE events
                SET source = 'dataset', organizer_id = NULL
                WHERE organizer_id IS NULL OR event_id <= ?
                """,
                (int(seeded_cutoff_id),),
            )
            dataset_marked = cursor.rowcount

            # Task F: Upgrade legacy pre-payment 'confirmed' bookings to 'paid' and sync checked_in
            cursor.execute(
                """
                UPDATE bookings
                SET status = 'paid'
                WHERE status = 'confirmed'
                """
            )
            upgraded_bookings = cursor.rowcount

            cursor.execute(
                """
                UPDATE bookings
                SET checked_in = 1
                WHERE checked_in = 0
                  AND EXISTS (
                      SELECT 1 FROM tickets t
                      WHERE t.booking_id = bookings.booking_id AND t.status = 'checked_in'
                  )
                """
            )
            synced_checkins = cursor.rowcount

            # Task F: Ensure every paid booking has one matching successful payment row
            missing_payments = cursor.execute(
                """
                SELECT b.booking_id, b.quantity, b.total_amount, e.ticket_price
                FROM bookings b
                JOIN events e ON e.event_id = b.event_id
                WHERE b.status = 'paid'
                  AND NOT EXISTS (
                      SELECT 1 FROM payments p WHERE p.booking_id = b.booking_id
                  )
                """
            ).fetchall()

            inserted_payments = 0
            for row in missing_payments:
                amount = float(row["total_amount"] or 0.0)
                if amount <= 0.0:
                    amount = round(float(row["ticket_price"] or 0.0) * int(row["quantity"] or 1), 2)
                order_id = f"migrated_order_{row['booking_id']}"
                payment_id = f"migrated_pay_{row['booking_id']}"
                cursor.execute(
                    """
                    INSERT OR IGNORE INTO payments (
                        booking_id, amount, currency, gateway_order_id, gateway_payment_id, status
                    ) VALUES (?, ?, 'INR', ?, ?, 'paid')
                    """,
                    (row["booking_id"], amount, order_id, payment_id),
                )
                inserted_payments += cursor.rowcount
    finally:
        database.DB_PATH = orig_path

    return {
        "backup_path": backup_path,
        "dataset_rows_tagged": dataset_marked,
        "legacy_bookings_upgraded": upgraded_bookings,
        "checkins_synced": synced_checkins,
        "payments_backfilled": inserted_payments,
    }


if __name__ == "__main__":
    summary = migrate_database()
    print("[+] Migration summary:", summary)
