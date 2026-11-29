import sqlite3
from contextlib import contextmanager
from backend.config import DB_PATH


def get_db_connection():
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def db_session():
    """Transactional context manager guaranteeing commit/rollback and connection closure."""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        yield conn, cursor
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _ensure_column(cursor, table_name, column_name, column_def):
    existing = {row["name"] for row in cursor.execute(f"PRAGMA table_info({table_name})").fetchall()}
    if column_name not in existing:
        cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_def}")


def init_db():
    conn = get_db_connection()
    try:
        cursor = conn.cursor()

        # 1. USERS table
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'user', -- 'user' or 'organizer'
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """)

        # 2. EVENTS table (includes organizer_id, source, capacity, 11 model fields, predicted_attendance)
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            organizer_id INTEGER,
            source TEXT NOT NULL DEFAULT 'organizer', -- 'dataset' or 'organizer'
            title TEXT NOT NULL,
            event_type TEXT NOT NULL,
            location TEXT NOT NULL,
            weather TEXT NOT NULL,
            day_of_week TEXT NOT NULL,
            ticket_price REAL NOT NULL DEFAULT 0.0,
            number_of_speakers INTEGER NOT NULL DEFAULT 1,
            duration_hours REAL NOT NULL DEFAULT 2.0,
            topic TEXT NOT NULL,
            sponsor TEXT NOT NULL,
            marketing_budget REAL NOT NULL DEFAULT 0.0,
            social_media_promotion INTEGER NOT NULL DEFAULT 0,
            previous_attendance INTEGER NOT NULL DEFAULT 0,
            predicted_attendance REAL,
            capacity INTEGER NOT NULL DEFAULT 1000,
            registrations INTEGER NOT NULL DEFAULT 0,
            attendance INTEGER NOT NULL DEFAULT 0,
            cancellations INTEGER NOT NULL DEFAULT 0,
            revenue REAL NOT NULL DEFAULT 0.0,
            event_date TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (organizer_id) REFERENCES users(user_id)
        )
        """)
        _ensure_column(cursor, "events", "organizer_id", "INTEGER")
        _ensure_column(cursor, "events", "source", "TEXT NOT NULL DEFAULT 'organizer'")
        _ensure_column(cursor, "events", "predicted_attendance", "REAL")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_events_owner ON events(organizer_id, source)")

        # 3. MODEL_VERSIONS table
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS model_versions (
            model_version_id INTEGER PRIMARY KEY AUTOINCREMENT,
            version_name TEXT NOT NULL,
            mae REAL NOT NULL,
            level_0_mae REAL,
            trained_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            file_path TEXT
        )
        """)

        # 4. RECOMMENDATION_REQUEST table
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS recommendation_requests (
            request_id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            preference_fields TEXT NOT NULL,
            model_version_id INTEGER,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(user_id),
            FOREIGN KEY (model_version_id) REFERENCES model_versions(model_version_id)
        )
        """)

        # 5. RECOMMENDATION_RESULT table
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS recommendation_results (
            result_id INTEGER PRIMARY KEY AUTOINCREMENT,
            request_id INTEGER NOT NULL,
            event_id INTEGER NOT NULL,
            recommendation_score REAL NOT NULL,
            predicted_attendance REAL NOT NULL,
            justification TEXT,
            FOREIGN KEY (request_id) REFERENCES recommendation_requests(request_id),
            FOREIGN KEY (event_id) REFERENCES events(event_id)
        )
        """)

        # 6. PREDICTIONS table (FR-2.9, NFR-3)
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS predictions (
            prediction_id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id INTEGER NOT NULL,
            model_version_id INTEGER,
            model_version_name TEXT,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            predicted_value REAL NOT NULL,
            corrected_value REAL,
            FOREIGN KEY (event_id) REFERENCES events(event_id)
        )
        """)

        # 7. BOOKINGS table (id, user_id, event_id, ticket_code, status, checked_in)
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS bookings (
            booking_id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            event_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 1,
            total_amount REAL NOT NULL,
            ticket_code TEXT,
            status TEXT NOT NULL DEFAULT 'pending_payment', -- 'pending_payment', 'paid', 'failed', 'cancelled'
            checked_in INTEGER NOT NULL DEFAULT 0,
            booked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(user_id),
            FOREIGN KEY (event_id) REFERENCES events(event_id)
        )
        """)
        _ensure_column(cursor, "bookings", "ticket_code", "TEXT")
        _ensure_column(cursor, "bookings", "checked_in", "INTEGER NOT NULL DEFAULT 0")

        # 8. PAYMENTS table (id, booking_id, amount, gateway_order_id, status)
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS payments (
            payment_id INTEGER PRIMARY KEY AUTOINCREMENT,
            booking_id INTEGER NOT NULL,
            amount REAL NOT NULL,
            currency TEXT NOT NULL DEFAULT 'INR',
            gateway_order_id TEXT UNIQUE NOT NULL,
            gateway_payment_id TEXT,
            gateway_signature TEXT,
            status TEXT NOT NULL DEFAULT 'created', -- 'created', 'paid', 'failed'
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (booking_id) REFERENCES bookings(booking_id)
        )
        """)

        # 9. TICKETS table (individual pass + QR token per ticket in a booking)
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS tickets (
            ticket_id INTEGER PRIMARY KEY AUTOINCREMENT,
            booking_id INTEGER NOT NULL,
            event_id INTEGER NOT NULL,
            ticket_code TEXT UNIQUE NOT NULL,
            qr_token TEXT UNIQUE NOT NULL,
            status TEXT NOT NULL DEFAULT 'valid', -- 'valid', 'checked_in', 'cancelled'
            FOREIGN KEY (booking_id) REFERENCES bookings(booking_id),
            FOREIGN KEY (event_id) REFERENCES events(event_id)
        )
        """)

        # 10. ATTENDANCE table
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS attendance (
            attendance_id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id INTEGER UNIQUE NOT NULL,
            event_id INTEGER NOT NULL,
            checked_in_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            checkin_by TEXT DEFAULT 'scanner_gate',
            FOREIGN KEY (ticket_id) REFERENCES tickets(ticket_id),
            FOREIGN KEY (event_id) REFERENCES events(event_id)
        )
        """)

        # 11. AUDIT_LOGS table (append-only via triggers)
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            action TEXT NOT NULL,
            entity_type TEXT,
            entity_id INTEGER,
            details TEXT,
            ip_address TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(user_id)
        )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_logs(user_id, created_at DESC, id DESC)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_logs(entity_type, entity_id)")
        cursor.execute("""
        CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_logs
        BEGIN
            SELECT RAISE(ABORT, 'audit_logs is append-only');
        END;
        """)
        cursor.execute("""
        CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_logs
        BEGIN
            SELECT RAISE(ABORT, 'audit_logs is append-only');
        END;
        """)

        conn.commit()
    finally:
        conn.close()
    print("[+] Database initialized successfully.")


if __name__ == "__main__":
    init_db()
