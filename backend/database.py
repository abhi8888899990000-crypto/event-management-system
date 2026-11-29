import os
import re
import sqlite3
from contextlib import contextmanager
from backend.config import DB_PATH


_TABLE_PRIMARY_KEYS = {
    "users": "user_id",
    "events": "event_id",
    "model_versions": "model_version_id",
    "recommendation_requests": "request_id",
    "recommendation_results": "result_id",
    "predictions": "prediction_id",
    "bookings": "booking_id",
    "payments": "payment_id",
    "tickets": "ticket_id",
    "attendance": "attendance_id",
    "audit_logs": "id",
}

_INSERT_RE = re.compile(r"^\s*INSERT\s+(?:OR\s+IGNORE\s+)?INTO\s+([a-zA-Z_][a-zA-Z0-9_]*)\b", re.IGNORECASE)
_OR_IGNORE_RE = re.compile(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b", re.IGNORECASE)


def _normalize_pg_url(url):
    url = (url or "").strip()
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://"):]
    return url


def get_database_url():
    """Return pooled Neon/Postgres URL (DATABASE_URL) for runtime queries."""
    return _normalize_pg_url(os.environ.get("DATABASE_URL", ""))


def get_direct_database_url():
    """Return unpooled/direct Neon URL (DATABASE_URL_UNPOOLED) for DDL/migrations per Neon best practices."""
    direct = _normalize_pg_url(os.environ.get("DATABASE_URL_UNPOOLED", ""))
    return direct or get_database_url()


def is_postgres():
    if os.environ.get("GATHERLY_USE_SQLITE") == "1":
        return False
    return get_database_url().startswith("postgresql://")


def json_int_expr(column_expr, key):
    """Return a SQL expression extracting an integer JSON property for either SQLite or PostgreSQL."""
    if is_postgres():
        return (
            f"CASE WHEN ({column_expr}::jsonb->>'{key}') ~ '^[0-9]+$' "
            f"THEN ({column_expr}::jsonb->>'{key}')::INTEGER ELSE NULL END"
        )
    return f"CAST(json_extract({column_expr}, '$.{key}') AS INTEGER)"


def _replace_qmark_placeholders(sql):
    """Convert SQLite '?' positional parameters to '%s' outside string literals."""
    out = []
    in_single = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = not in_single
        elif ch == "?" and not in_single:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _translate_sql_for_postgres(sql):
    """Adapt SQLite-style parameterized statements for PostgreSQL psycopg execution."""
    translated = _replace_qmark_placeholders(sql)
    has_or_ignore = bool(_OR_IGNORE_RE.search(translated))
    if has_or_ignore:
        translated = _OR_IGNORE_RE.sub("INSERT INTO", translated)
        if "ON CONFLICT" not in translated.upper():
            translated = translated.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"

    returning_pk = None
    if not has_or_ignore:
        m = _INSERT_RE.match(translated)
        if m and "RETURNING" not in translated.upper():
            table = m.group(1).lower()
            pk = _TABLE_PRIMARY_KEYS.get(table)
            if pk:
                returning_pk = pk
                translated = translated.rstrip().rstrip(";") + f" RETURNING {pk}"

    return translated, returning_pk


class _PostgresCursorWrapper:
    """Compatibility wrapper exposing sqlite3.Cursor attributes (.lastrowid, .rowcount) on psycopg cursors."""

    def __init__(self, cursor):
        self._cur = cursor
        self.lastrowid = None

    @property
    def rowcount(self):
        return self._cur.rowcount

    def execute(self, sql, params=None):
        pg_sql, returning_pk = _translate_sql_for_postgres(sql)
        if params is None:
            self._cur.execute(pg_sql)
        else:
            self._cur.execute(pg_sql, tuple(params))

        if returning_pk:
            row = self._cur.fetchone()
            self.lastrowid = row[returning_pk] if row else None
        else:
            self.lastrowid = None
        return self

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    def __getattr__(self, name):
        return getattr(self._cur, name)


def _connect_postgres(direct=False):
    import psycopg
    from psycopg.rows import dict_row

    conn_url = get_direct_database_url() if direct else get_database_url()
    # Disable server-side prepared statements when connecting via Neon PgBouncer (-pooler)
    connect_kwargs = {"row_factory": dict_row, "connect_timeout": 15}
    if not direct and "-pooler" in conn_url:
        connect_kwargs["prepare_threshold"] = None
    return psycopg.connect(conn_url, **connect_kwargs)


def get_db_connection(direct=False):
    if is_postgres():
        return _connect_postgres(direct=direct)
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def db_session():
    """Transactional context manager guaranteeing commit/rollback and connection closure."""
    conn = get_db_connection()
    pg = is_postgres()
    try:
        raw_cursor = conn.cursor()
        cursor = _PostgresCursorWrapper(raw_cursor) if pg else raw_cursor
        yield conn, cursor
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _ensure_column(cursor, table_name, column_name, column_def):
    if is_postgres():
        row = cursor.execute(
            """
            SELECT 1 AS present
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = ? AND column_name = ?
            """,
            (table_name.lower(), column_name.lower()),
        ).fetchone()
        if not row:
            cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS {column_name} {column_def}")
        return

    existing = {row["name"] for row in cursor.execute(f"PRAGMA table_info({table_name})").fetchall()}
    if column_name not in existing:
        cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_def}")


def _init_postgres(conn, raw_cursor):
    cursor = _PostgresCursorWrapper(raw_cursor)
    now_expr = "to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')"

    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS users (
        user_id SERIAL PRIMARY KEY,
        name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'user',
        created_at TEXT DEFAULT {now_expr}
    )
    """)

    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS events (
        event_id SERIAL PRIMARY KEY,
        organizer_id INTEGER REFERENCES users(user_id),
        source TEXT NOT NULL DEFAULT 'organizer',
        title TEXT NOT NULL,
        event_type TEXT NOT NULL,
        location TEXT NOT NULL,
        weather TEXT NOT NULL,
        day_of_week TEXT NOT NULL,
        ticket_price DOUBLE PRECISION NOT NULL DEFAULT 0.0,
        number_of_speakers INTEGER NOT NULL DEFAULT 1,
        duration_hours DOUBLE PRECISION NOT NULL DEFAULT 2.0,
        topic TEXT NOT NULL,
        sponsor TEXT NOT NULL,
        marketing_budget DOUBLE PRECISION NOT NULL DEFAULT 0.0,
        social_media_promotion INTEGER NOT NULL DEFAULT 0,
        previous_attendance INTEGER NOT NULL DEFAULT 0,
        predicted_attendance DOUBLE PRECISION,
        capacity INTEGER NOT NULL DEFAULT 1000,
        registrations INTEGER NOT NULL DEFAULT 0,
        attendance INTEGER NOT NULL DEFAULT 0,
        cancellations INTEGER NOT NULL DEFAULT 0,
        revenue DOUBLE PRECISION NOT NULL DEFAULT 0.0,
        event_date TEXT NOT NULL,
        created_at TEXT DEFAULT {now_expr}
    )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_events_owner ON events(organizer_id, source)")

    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS model_versions (
        model_version_id SERIAL PRIMARY KEY,
        version_name TEXT NOT NULL,
        mae DOUBLE PRECISION NOT NULL,
        level_0_mae DOUBLE PRECISION,
        trained_at TEXT DEFAULT {now_expr},
        file_path TEXT
    )
    """)

    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS recommendation_requests (
        request_id SERIAL PRIMARY KEY,
        user_id INTEGER REFERENCES users(user_id),
        preference_fields TEXT NOT NULL,
        model_version_id INTEGER REFERENCES model_versions(model_version_id),
        timestamp TEXT DEFAULT {now_expr}
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS recommendation_results (
        result_id SERIAL PRIMARY KEY,
        request_id INTEGER NOT NULL REFERENCES recommendation_requests(request_id),
        event_id INTEGER NOT NULL REFERENCES events(event_id),
        recommendation_score DOUBLE PRECISION NOT NULL,
        predicted_attendance DOUBLE PRECISION NOT NULL,
        justification TEXT
    )
    """)

    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS predictions (
        prediction_id SERIAL PRIMARY KEY,
        event_id INTEGER NOT NULL REFERENCES events(event_id),
        model_version_id INTEGER,
        model_version_name TEXT,
        timestamp TEXT DEFAULT {now_expr},
        predicted_value DOUBLE PRECISION NOT NULL,
        corrected_value DOUBLE PRECISION
    )
    """)

    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS bookings (
        booking_id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(user_id),
        event_id INTEGER NOT NULL REFERENCES events(event_id),
        quantity INTEGER NOT NULL DEFAULT 1,
        total_amount DOUBLE PRECISION NOT NULL,
        ticket_code TEXT,
        status TEXT NOT NULL DEFAULT 'pending_payment',
        checked_in INTEGER NOT NULL DEFAULT 0,
        booked_at TEXT DEFAULT {now_expr}
    )
    """)

    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS payments (
        payment_id SERIAL PRIMARY KEY,
        booking_id INTEGER NOT NULL REFERENCES bookings(booking_id),
        amount DOUBLE PRECISION NOT NULL,
        currency TEXT NOT NULL DEFAULT 'INR',
        gateway_order_id TEXT UNIQUE NOT NULL,
        gateway_payment_id TEXT,
        gateway_signature TEXT,
        status TEXT NOT NULL DEFAULT 'created',
        created_at TEXT DEFAULT {now_expr},
        updated_at TEXT DEFAULT {now_expr}
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS tickets (
        ticket_id SERIAL PRIMARY KEY,
        booking_id INTEGER NOT NULL REFERENCES bookings(booking_id),
        event_id INTEGER NOT NULL REFERENCES events(event_id),
        ticket_code TEXT UNIQUE NOT NULL,
        qr_token TEXT UNIQUE NOT NULL,
        status TEXT NOT NULL DEFAULT 'valid'
    )
    """)

    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS attendance (
        attendance_id SERIAL PRIMARY KEY,
        ticket_id INTEGER UNIQUE NOT NULL REFERENCES tickets(ticket_id),
        event_id INTEGER NOT NULL REFERENCES events(event_id),
        checked_in_at TEXT DEFAULT {now_expr},
        checkin_by TEXT DEFAULT 'scanner_gate'
    )
    """)

    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS audit_logs (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(user_id),
        role TEXT NOT NULL,
        action TEXT NOT NULL,
        entity_type TEXT,
        entity_id INTEGER,
        details TEXT,
        ip_address TEXT,
        created_at TEXT NOT NULL DEFAULT {now_expr}
    )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_logs(user_id, created_at DESC, id DESC)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_logs(entity_type, entity_id)")
    cursor.execute("""
    CREATE OR REPLACE FUNCTION prevent_audit_log_mutation()
    RETURNS TRIGGER AS $$
    BEGIN
        RAISE EXCEPTION 'audit_logs is append-only';
    END;
    $$ LANGUAGE plpgsql
    """)
    cursor.execute("""
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'audit_no_update') THEN
            CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_logs
            FOR EACH ROW EXECUTE FUNCTION prevent_audit_log_mutation();
        END IF;
        IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'audit_no_delete') THEN
            CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit_logs
            FOR EACH ROW EXECUTE FUNCTION prevent_audit_log_mutation();
        END IF;
    END;
    $$
    """)
    conn.commit()


def init_db():
    # Use direct/unpooled connection for schema DDL & triggers per Neon best practices
    conn = get_db_connection(direct=True)
    try:
        cursor = conn.cursor()
        if is_postgres():
            _init_postgres(conn, cursor)
            print("[+] Database initialized successfully (PostgreSQL).")
            return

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
