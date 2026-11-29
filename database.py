import secrets
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, timedelta

from flask import abort, current_app, g

from config import CODE_ALPHABET, DB_PATH, MAX_SQLITE_INT, ROWS_PER_HALL, SEATS_PER_ROW


SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT    NOT NULL,
    category    TEXT    NOT NULL CHECK (category IN ('Концерт', 'Театр')),
    venue       TEXT    NOT NULL,
    event_date  TEXT    NOT NULL,
    price       INTEGER NOT NULL CHECK (price >= 0)
);

CREATE TABLE IF NOT EXISTS seats (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id    INTEGER NOT NULL REFERENCES events (id) ON DELETE CASCADE,
    row_num     INTEGER NOT NULL,
    seat_num    INTEGER NOT NULL,
    is_booked   INTEGER NOT NULL DEFAULT 0 CHECK (is_booked IN (0, 1)),
    UNIQUE (event_id, row_num, seat_num)
);

CREATE TABLE IF NOT EXISTS bookings (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_code  TEXT    NOT NULL UNIQUE,
    event_id     INTEGER NOT NULL REFERENCES events (id),
    seat_id      INTEGER NOT NULL UNIQUE REFERENCES seats (id),
    buyer_name   TEXT    NOT NULL,
    buyer_phone  TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS app_state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class SeatUnavailable(Exception):
    """Место уже занято или не относится к выбранному мероприятию."""


def connect_db(db_path=DB_PATH):
    connection = sqlite3.connect(db_path, timeout=10, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def get_db():
    if "db" not in g:
        g.db = connect_db(current_app.config.get("DATABASE_PATH", DB_PATH))
    return g.db


def close_db(_exception):
    db = g.pop("db", None)
    if db is not None:
        db.close()


@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield db
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def seed_demo_data(db):
    def upcoming(days, time):
        return f"{(date.today() + timedelta(days=days)).isoformat()} {time}"

    demo_events = (
        ("Большой праздничный концерт", "Концерт",
         "Кохи Борбад, Душанбе", upcoming(7, "18:00"), 150),
        ("Балет «Лейли и Меджнун»", "Театр",
         "Театр оперы и балета им. С. Айни, Душанбе", upcoming(14, "17:00"), 120),
        ("Симфонический вечер при свечах", "Концерт",
         "Камерный зал филармонии, Душанбе", upcoming(21, "19:00"), 100),
    )

    db.executemany(
        "INSERT INTO events (title, category, venue, event_date, price) "
        "VALUES (?, ?, ?, ?, ?)",
        demo_events,
    )


def ensure_halls(db):
    event_ids = [row["id"] for row in db.execute("SELECT id FROM events")]
    db.executemany(
        "INSERT OR IGNORE INTO seats (event_id, row_num, seat_num, is_booked) "
        "VALUES (?, ?, ?, 0)",
        [
            (event_id, row, seat)
            for event_id in event_ids
            for row in range(1, ROWS_PER_HALL + 1)
            for seat in range(1, SEATS_PER_ROW + 1)
        ],
    )


def init_db(db_path=DB_PATH):
    with closing(connect_db(db_path)) as db:
        db.executescript(SCHEMA)
        with transaction(db):
            seeded = db.execute(
                "SELECT 1 FROM app_state WHERE key = 'demo_data_initialized'"
            ).fetchone()
            if seeded is None:
                if db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0:
                    seed_demo_data(db)
                db.execute(
                    "INSERT INTO app_state (key, value) VALUES "
                    "('demo_data_initialized', '1')"
                )
            ensure_halls(db)


def create_event(db, title, category, venue, event_date, price):
    with transaction(db):
        cursor = db.execute(
            "INSERT INTO events (title, category, venue, event_date, price) "
            "VALUES (?, ?, ?, ?, ?)",
            (title, category, venue, event_date, price),
        )
        event_id = cursor.lastrowid
        db.executemany(
            "INSERT INTO seats (event_id, row_num, seat_num, is_booked) "
            "VALUES (?, ?, ?, 0)",
            (
                (event_id, row_num, seat_num)
                for row_num in range(1, ROWS_PER_HALL + 1)
                for seat_num in range(1, SEATS_PER_ROW + 1)
            ),
        )
    return event_id


def update_event(db, event_id, title, category, venue, event_date, price):
    with transaction(db):
        cursor = db.execute(
            "UPDATE events SET title = ?, category = ?, venue = ?, "
            "event_date = ?, price = ? WHERE id = ?",
            (title, category, venue, event_date, price, event_id),
        )
    return cursor.rowcount == 1


def delete_event(db, event_id):
    with transaction(db):
        db.execute("DELETE FROM bookings WHERE event_id = ?", (event_id,))
        cursor = db.execute("DELETE FROM events WHERE id = ?", (event_id,))
    return cursor.rowcount == 1


def update_booking_owner(db, event_id, seat_id, name, phone):
    with transaction(db):
        cursor = db.execute(
            "UPDATE bookings SET buyer_name = ?, buyer_phone = ? "
            "WHERE event_id = ? AND seat_id = ?",
            (name, phone, event_id, seat_id),
        )
    return cursor.rowcount == 1


def release_seat(db, event_id, seat_id):
    with transaction(db):
        booking = db.execute(
            "SELECT id FROM bookings WHERE event_id = ? AND seat_id = ?",
            (event_id, seat_id),
        ).fetchone()
        if booking is None:
            return False

        db.execute("DELETE FROM bookings WHERE id = ?", (booking["id"],))
        db.execute(
            "UPDATE seats SET is_booked = 0 WHERE id = ? AND event_id = ?",
            (seat_id, event_id),
        )
    return True


def fetch_event(db, event_id):
    event = None
    if event_id <= MAX_SQLITE_INT:
        event = db.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
    if event is None:
        abort(404)
    return event


def fetch_seats(db, event_id):
    rows = db.execute(
        "SELECT id, row_num, seat_num, is_booked FROM seats "
        "WHERE event_id = ? ORDER BY row_num, seat_num",
        (event_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def generate_ticket_code(db):
    while True:
        code = "SHN-" + "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
        exists = db.execute(
            "SELECT 1 FROM bookings WHERE ticket_code = ?", (code,)
        ).fetchone()
        if not exists:
            return code


def book_seat(db, event_id, seat_id, name, phone):
    with transaction(db):
        updated = db.execute(
            "UPDATE seats SET is_booked = 1 "
            "WHERE id = ? AND event_id = ? AND is_booked = 0",
            (seat_id, event_id),
        )
        if updated.rowcount != 1:
            raise SeatUnavailable

        code = generate_ticket_code(db)
        db.execute(
            "INSERT INTO bookings (ticket_code, event_id, seat_id, buyer_name, buyer_phone) "
            "VALUES (?, ?, ?, ?, ?)",
            (code, event_id, seat_id, name, phone),
        )
    return code
