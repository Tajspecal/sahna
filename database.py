import secrets
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, timedelta

from flask import abort, current_app, g

from config import (
    CODE_ALPHABET,
    DB_PATH,
    DEFAULT_VENUE,
    FRONT_ROW_END,
    MAX_SQLITE_INT,
    MIDDLE_ROW_END,
    PRICE_TIER_INCREMENT,
    ROWS_PER_HALL,
    SEATS_PER_ROW,
)


SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT    NOT NULL,
    category    TEXT    NOT NULL,
    venue       TEXT    NOT NULL,
    event_date  TEXT    NOT NULL,
    price       INTEGER NOT NULL CHECK (price >= 0),
    duration_minutes INTEGER CHECK (duration_minutes IS NULL OR duration_minutes BETWEEN 1 AND 1440),
    age_limit   INTEGER CHECK (age_limit IS NULL OR age_limit IN (0, 6, 12, 16, 18))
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
    buyer_phone  TEXT    NOT NULL,
    price        INTEGER NOT NULL CHECK (price >= 0)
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
         DEFAULT_VENUE, upcoming(7, "18:00"), 150),
        ("Балет «Лейли и Меджнун»", "Театр",
         DEFAULT_VENUE, upcoming(14, "17:00"), 120),
        ("Симфонический вечер при свечах", "Концерт",
         DEFAULT_VENUE, upcoming(21, "19:00"), 100),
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


def migrate_events_schema(db):
    columns = {
        row["name"] for row in db.execute("PRAGMA table_info(events)")
    }
    if "duration_minutes" not in columns:
        db.execute(
            "ALTER TABLE events ADD COLUMN duration_minutes INTEGER "
            "CHECK (duration_minutes IS NULL OR duration_minutes BETWEEN 1 AND 1440)"
        )
    if "age_limit" not in columns:
        db.execute(
            "ALTER TABLE events ADD COLUMN age_limit INTEGER "
            "CHECK (age_limit IS NULL OR age_limit IN (0, 6, 12, 16, 18))"
        )

    table_sql = db.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'events'"
    ).fetchone()["sql"]
    if "CHECK (category IN" not in table_sql:
        return

    db.execute("PRAGMA foreign_keys = OFF")
    try:
        with transaction(db):
            db.execute(
                """
                CREATE TABLE events_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL,
                    venue TEXT NOT NULL,
                    event_date TEXT NOT NULL,
                    price INTEGER NOT NULL CHECK (price >= 0),
                    duration_minutes INTEGER
                        CHECK (duration_minutes IS NULL OR duration_minutes BETWEEN 1 AND 1440),
                    age_limit INTEGER
                        CHECK (age_limit IS NULL OR age_limit IN (0, 6, 12, 16, 18))
                )
                """
            )
            db.execute(
                """
                INSERT INTO events_new
                    (id, title, category, venue, event_date, price,
                     duration_minutes, age_limit)
                SELECT id, title, category, venue, event_date, price,
                       duration_minutes, age_limit
                FROM events
                """
            )
            db.execute("DROP TABLE events")
            db.execute("ALTER TABLE events_new RENAME TO events")
    finally:
        db.execute("PRAGMA foreign_keys = ON")


def init_db(db_path=DB_PATH):
    with closing(connect_db(db_path)) as db:
        db.executescript(SCHEMA)
        migrate_events_schema(db)
        with transaction(db):
            booking_columns = {
                row["name"] for row in db.execute("PRAGMA table_info(bookings)")
            }
            if "price" not in booking_columns:
                db.execute(
                    "ALTER TABLE bookings ADD COLUMN price INTEGER NOT NULL DEFAULT 0"
                )
                db.execute(
                    """
                    UPDATE bookings
                    SET price = (
                        SELECT events.price
                        FROM events
                        WHERE events.id = bookings.event_id
                    )
                    """
                )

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
            db.execute("UPDATE events SET venue = ?", (DEFAULT_VENUE,))
            ensure_halls(db)


def create_event(db, title, category, event_date, price, duration_minutes, age_limit):
    with transaction(db):
        cursor = db.execute(
            "INSERT INTO events "
            "(title, category, venue, event_date, price, duration_minutes, age_limit) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (title, category, DEFAULT_VENUE, event_date, price, duration_minutes, age_limit),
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


def update_event(
    db, event_id, title, category, event_date, price, duration_minutes, age_limit
):
    with transaction(db):
        cursor = db.execute(
            "UPDATE events SET title = ?, category = ?, venue = ?, "
            "event_date = ?, price = ?, duration_minutes = ?, age_limit = ? "
            "WHERE id = ?",
            (
                title, category, DEFAULT_VENUE, event_date, price,
                duration_minutes, age_limit, event_id,
            ),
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
        """
        SELECT s.id, s.row_num, s.seat_num, s.is_booked, e.price AS base_price
        FROM seats AS s
        JOIN events AS e ON e.id = s.event_id
        WHERE s.event_id = ?
        ORDER BY s.row_num, s.seat_num
        """,
        (event_id,),
    ).fetchall()
    seats = []
    for row in rows:
        seat = dict(row)
        seat["price"] = seat_price_for_row(seat.pop("base_price"), seat["row_num"])
        seats.append(seat)
    return seats


def seat_price_for_row(base_price, row_num):
    if row_num <= FRONT_ROW_END:
        return base_price + PRICE_TIER_INCREMENT * 2
    if row_num <= MIDDLE_ROW_END:
        return base_price + PRICE_TIER_INCREMENT
    return base_price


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

        seat = db.execute(
            """
            SELECT s.row_num, e.price AS base_price
            FROM seats AS s
            JOIN events AS e ON e.id = s.event_id
            WHERE s.id = ? AND s.event_id = ?
            """,
            (seat_id, event_id),
        ).fetchone()
        price = seat_price_for_row(seat["base_price"], seat["row_num"])
        code = generate_ticket_code(db)
        db.execute(
            "INSERT INTO bookings "
            "(ticket_code, event_id, seat_id, buyer_name, buyer_phone, price) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (code, event_id, seat_id, name, phone, price),
        )
    return code
