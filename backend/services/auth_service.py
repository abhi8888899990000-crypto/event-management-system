from werkzeug.security import generate_password_hash, check_password_hash
from backend.database import db_session


def register_user(name, email, password, role="user"):
    name = (name or "").strip()
    email = (email or "").strip().lower()
    password = (password or "").strip()

    if not name or not email or not password:
        raise ValueError("Name, email, and password are required.")

    if role not in ["user", "organizer", "admin"]:
        role = "user"

    hashed_pw = generate_password_hash(password)
    with db_session() as (_conn, cursor):
        cursor.execute("SELECT user_id FROM users WHERE LOWER(email) = LOWER(?)", (email,))
        if cursor.fetchone():
            raise ValueError(f"User with email '{email}' already exists.")

        cursor.execute(
            """
            INSERT INTO users (name, email, password_hash, role)
            VALUES (?, ?, ?, ?)
            """,
            (name, email, hashed_pw, role),
        )
        user_id = cursor.lastrowid

    return {
        "user_id": user_id,
        "name": name,
        "email": email,
        "role": role,
    }


def authenticate_user(email, password):
    email = (email or "").strip().lower()
    password = (password or "").strip()

    if not email or not password:
        return None

    with db_session() as (_conn, cursor):
        cursor.execute("SELECT * FROM users WHERE LOWER(email) = LOWER(?)", (email,))
        user = cursor.fetchone()

    if not user or not check_password_hash(user["password_hash"], password):
        return None

    return {
        "user_id": user["user_id"],
        "name": user["name"],
        "email": user["email"],
        "role": user["role"],
    }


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
