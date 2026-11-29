from werkzeug.security import generate_password_hash, check_password_hash
from backend.database import db_session


def register_user(name=None, email=None, password=None, role="user", username=None):
    resolved_username = (username or name or "").strip()
    resolved_email = (email or "").strip().lower()
    password = (password or "").strip()

    if not resolved_username or not password:
        raise ValueError("Username and password are required.")

    if role not in ["user", "organizer", "admin"]:
        role = "user"

    stored_email = resolved_email or resolved_username.lower()
    hashed_pw = generate_password_hash(password)
    with db_session() as (_conn, cursor):
        if resolved_email:
            cursor.execute("SELECT user_id FROM users WHERE LOWER(email) = LOWER(?)", (stored_email,))
            if cursor.fetchone():
                raise ValueError(f"User with email '{stored_email}' already exists.")
        else:
            cursor.execute(
                "SELECT user_id FROM users WHERE LOWER(name) = LOWER(?) OR LOWER(email) = LOWER(?)",
                (resolved_username, stored_email),
            )
            if cursor.fetchone():
                raise ValueError(f"Username '{resolved_username}' is already taken.")

        cursor.execute(
            """
            INSERT INTO users (name, email, password_hash, role)
            VALUES (?, ?, ?, ?)
            """,
            (resolved_username, stored_email, hashed_pw, role),
        )
        user_id = cursor.lastrowid

    return {
        "user_id": user_id,
        "name": resolved_username,
        "username": resolved_username,
        "email": stored_email,
        "role": role,
    }


def authenticate_user(email=None, password=None, username=None):
    identifier = (username or email or "").strip().lower()
    password = (password or "").strip()

    if not identifier or not password:
        return None

    with db_session() as (_conn, cursor):
        rows = cursor.execute(
            """
            SELECT * FROM users
            WHERE LOWER(email) = LOWER(?) OR LOWER(name) = LOWER(?)
            ORDER BY CASE WHEN LOWER(email) = LOWER(?) THEN 0 ELSE 1 END, user_id DESC
            """,
            (identifier, identifier, identifier),
        ).fetchall()

    for user in rows:
        if check_password_hash(user["password_hash"], password):
            return {
                "user_id": user["user_id"],
                "name": user["name"],
                "username": user["name"],
                "email": user["email"],
                "role": user["role"],
            }

    return None


def switch_user_role(user_id, target_role):
    """Switch the active role ('user' or 'organizer') for an existing authenticated user."""
    if target_role not in ("user", "organizer"):
        raise ValueError("Role must be 'user' or 'organizer'.")

    with db_session() as (_conn, cursor):
        row = cursor.execute(
            "SELECT user_id, name, email, role FROM users WHERE user_id = ?",
            (int(user_id),),
        ).fetchone()
        if not row:
            raise ValueError("User not found.")

        user_dict = dict(row)
        if user_dict["email"] not in ("attendee@eventms.com", "organizer@eventms.com"):
            cursor.execute(
                "UPDATE users SET role = ? WHERE user_id = ?",
                (target_role, int(user_id)),
            )

    user_dict["role"] = target_role
    return user_dict


def seed_default_users():
    """Seed demo organizer and demo user accounts for convenience."""
    test_accounts = [
        ("Event Organizer", "organizer@eventms.com", "Admin@123", "organizer"),
        ("Demo Attendee", "attendee@eventms.com", "User@123", "user"),
    ]
    for name, email, pw, role in test_accounts:
        try:
            register_user(name, email, pw, role)
        except ValueError:
            pass
