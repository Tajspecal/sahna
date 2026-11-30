import json
import secrets
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, timedelta
from pathlib import Path

from flask import abort, current_app, g

from config import (
    CODE_ALPHABET,
    DB_PATH,
    DEFAULT_VENUE,
    VENUE_LAYOUTS,
    VENUES,
    MAX_SQLITE_INT,
)


SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT    NOT NULL,
    category    TEXT    NOT NULL,
    venue       TEXT    NOT NULL,
    event_date  TEXT    NOT NULL,
    price       INTEGER NOT NULL CHECK (price >= 0),
    price_middle INTEGER NOT NULL CHECK (price_middle >= 0),
    price_front INTEGER NOT NULL CHECK (price_front >= 0),
    duration_minutes INTEGER CHECK (duration_minutes IS NULL OR duration_minutes BETWEEN 1 AND 1440),
    age_limit   INTEGER CHECK (age_limit IS NULL OR age_limit IN (0, 6, 12, 16, 18)),
    poster_image TEXT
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


class VenueChangeBlocked(Exception):
    """Место проведения нельзя менять после начала бронирования."""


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
         DEFAULT_VENUE, upcoming(7, "18:00"), 150, 250, 350),
        ("Балет «Лейли и Меджнун»", "Театр",
         DEFAULT_VENUE, upcoming(14, "17:00"), 120, 220, 320),
        ("Симфонический вечер при свечах", "Концерт",
         DEFAULT_VENUE, upcoming(21, "19:00"), 100, 200, 300),
    )

    db.executemany(
        "INSERT INTO events "
        "(title, category, venue, event_date, price, price_middle, price_front) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        demo_events,
    )


def ensure_halls(db):
    for event in db.execute("SELECT id, venue FROM events").fetchall():
        layout = VENUE_LAYOUTS[event["venue"]]
        row_counts = layout["row_seat_counts"]
        insert_event_seats(db, event["id"], event["venue"], ignore_existing=True)

        existing_seats = db.execute(
            """
            SELECT s.row_num, s.seat_num, s.is_booked, b.id AS booking_id
            FROM seats AS s
            LEFT JOIN bookings AS b ON b.seat_id = s.id
            WHERE s.event_id = ?
            """,
            (event["id"],),
        ).fetchall()
        for seat in existing_seats:
            row_num = seat["row_num"]
            seat_num = seat["seat_num"]
            is_valid = (
                1 <= row_num <= len(row_counts)
                and 1 <= seat_num <= row_counts[row_num - 1]
            )
            if not is_valid and (seat["is_booked"] or seat["booking_id"] is not None):
                raise RuntimeError(
                    f"Cannot apply venue layout for event {event['id']}: "
                    f"booked seat row {row_num}, seat {seat_num} is outside the layout."
                )

        for row_num, seat_count in enumerate(row_counts, start=1):
            db.execute(
                """
                DELETE FROM seats
                WHERE event_id = ? AND row_num = ?
                  AND (seat_num < 1 OR seat_num > ?)
                  AND is_booked = 0
                  AND NOT EXISTS (
                      SELECT 1 FROM bookings WHERE bookings.seat_id = seats.id
                  )
                """,
                (event["id"], row_num, seat_count),
            )
        db.execute(
            """
            DELETE FROM seats
            WHERE event_id = ? AND (row_num < 1 OR row_num > ?)
              AND is_booked = 0
              AND NOT EXISTS (
                  SELECT 1 FROM bookings WHERE bookings.seat_id = seats.id
              )
            """,
            (event["id"], len(row_counts)),
        )


def insert_event_seats(db, event_id, venue, ignore_existing=False):
    row_counts = VENUE_LAYOUTS[venue]["row_seat_counts"]
    insert = "INSERT OR IGNORE" if ignore_existing else "INSERT"
    db.executemany(
        f"{insert} INTO seats (event_id, row_num, seat_num, is_booked) "
        "VALUES (?, ?, ?, 0)",
        (
            (event_id, row_num, seat_num)
            for row_num, seat_count in enumerate(row_counts, start=1)
            for seat_num in range(1, seat_count + 1)
        ),
    )


def import_ticketon_events(db):
    catalog_path = Path(__file__).with_name("ticketon_events.json")
    with catalog_path.open(encoding="utf-8") as file:
        catalog_events = json.load(file)

    marker = "ticketon_bookable_events_imported"
    with transaction(db):
        imported = db.execute(
            "SELECT 1 FROM app_state WHERE key = ?", (marker,)
        ).fetchone()
        if imported is not None:
            return

        for event in catalog_events:
            price = event["price"]
            cursor = db.execute(
                "INSERT INTO events "
                "(title, category, venue, event_date, price, price_middle, "
                "price_front, duration_minutes, age_limit, poster_image) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    event["title"],
                    event["category"],
                    event["venue"],
                    event["event_date"],
                    price,
                    price,
                    price,
                    None,
                    event["age_limit"],
                    event["poster_image"],
                ),
            )
            insert_event_seats(db, cursor.lastrowid, event["venue"])

        db.execute(
            "INSERT INTO app_state (key, value) VALUES (?, '1')",
            (marker,),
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
    if "poster_image" not in columns:
        db.execute("ALTER TABLE events ADD COLUMN poster_image TEXT")
    if "price_middle" not in columns:
        db.execute(
            "ALTER TABLE events ADD COLUMN price_middle INTEGER "
            "CHECK (price_middle IS NULL OR price_middle >= 0)"
        )
    if "price_front" not in columns:
        db.execute(
            "ALTER TABLE events ADD COLUMN price_front INTEGER "
            "CHECK (price_front IS NULL OR price_front >= 0)"
        )

    for event in db.execute(
        "SELECT id, price, price_middle, price_front FROM events"
    ).fetchall():
        middle_price = event["price_middle"]
        front_price = event["price_front"]
        if middle_price is None or front_price is None:
            if middle_price is None:
                middle_price = min(event["price"] + 100, MAX_SQLITE_INT)
            if front_price is None:
                front_price = min(event["price"] + 200, MAX_SQLITE_INT)
            db.execute(
                "UPDATE events SET price_middle = ?, price_front = ? WHERE id = ?",
                (middle_price, front_price, event["id"]),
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
                    price_middle INTEGER NOT NULL CHECK (price_middle >= 0),
                    price_front INTEGER NOT NULL CHECK (price_front >= 0),
                    duration_minutes INTEGER
                        CHECK (duration_minutes IS NULL OR duration_minutes BETWEEN 1 AND 1440),
                    age_limit INTEGER
                        CHECK (age_limit IS NULL OR age_limit IN (0, 6, 12, 16, 18)),
                    poster_image TEXT
                )
                """
            )
            db.execute(
                """
                INSERT INTO events_new
                    (id, title, category, venue, event_date, price,
                     price_middle, price_front, duration_minutes, age_limit,
                     poster_image)
                SELECT id, title, category, venue, event_date, price,
                       price_middle, price_front,
                       duration_minutes, age_limit, poster_image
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
            db.execute(
                "UPDATE events SET venue = ? WHERE venue NOT IN (?, ?)",
                (DEFAULT_VENUE, *VENUES),
            )
            ensure_halls(db)
        import_ticketon_events(db)


def create_event(
    db,
    title,
    category,
    venue,
    event_date,
    price,
    price_middle,
    price_front,
    duration_minutes,
    age_limit,
    poster_image=None,
):
    with transaction(db):
        cursor = db.execute(
            "INSERT INTO events "
            "(title, category, venue, event_date, price, price_middle, price_front, "
            "duration_minutes, age_limit, poster_image) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                title, category, venue, event_date, price,
                price_middle, price_front, duration_minutes, age_limit,
                poster_image,
            ),
        )
        event_id = cursor.lastrowid
        insert_event_seats(db, event_id, venue)
    return event_id


def update_event(
    db,
    event_id,
    title,
    category,
    venue,
    event_date,
    price,
    price_middle,
    price_front,
    duration_minutes,
    age_limit,
    poster_image=None,
):
    with transaction(db):
        existing = db.execute(
            "SELECT venue FROM events WHERE id = ?", (event_id,)
        ).fetchone()
        if existing is None:
            return False
        if venue != existing["venue"]:
            booking_count = db.execute(
                "SELECT COUNT(*) FROM bookings WHERE event_id = ?", (event_id,)
            ).fetchone()[0]
            if booking_count:
                raise VenueChangeBlocked
            db.execute("DELETE FROM seats WHERE event_id = ?", (event_id,))
            insert_event_seats(db, event_id, venue)

        cursor = db.execute(
            "UPDATE events SET title = ?, category = ?, venue = ?, "
            "event_date = ?, price = ?, price_middle = ?, price_front = ?, "
            "duration_minutes = ?, age_limit = ?, "
            "poster_image = COALESCE(?, poster_image) "
            "WHERE id = ?",
            (
                title, category, venue, event_date, price,
                price_middle, price_front, duration_minutes, age_limit,
                poster_image, event_id,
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
        SELECT s.id, s.row_num, s.seat_num, s.is_booked,
               e.venue, e.price AS back_price, e.price_middle, e.price_front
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
        seat["price"] = seat_price_for_row(
            seat.pop("back_price"),
            seat.pop("price_middle"),
            seat.pop("price_front"),
            seat["row_num"],
            seat["venue"],
        )
        seat["price_tier"] = seat_price_tier_for_row(seat["venue"], seat["row_num"])
        seats.append(seat)
    return seats


def seat_price_tier_for_row(venue, row_num):
    layout = VENUE_LAYOUTS[venue]
    if row_num <= layout["front_row_end"]:
        return "front"
    if row_num <= layout["middle_row_end"]:
        return "middle"
    return "back"


def seat_price_for_row(back_price, middle_price, front_price, row_num, venue):
    tier = seat_price_tier_for_row(venue, row_num)
    if tier == "front":
        return front_price
    if tier == "middle":
        return middle_price
    return back_price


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
            SELECT s.row_num, e.venue, e.price AS back_price,
                   e.price_middle, e.price_front
            FROM seats AS s
            JOIN events AS e ON e.id = s.event_id
            WHERE s.id = ? AND s.event_id = ?
            """,
            (seat_id, event_id),
        ).fetchone()
        price = seat_price_for_row(
            seat["back_price"],
            seat["price_middle"],
            seat["price_front"],
            seat["row_num"],
            seat["venue"],
        )
        code = generate_ticket_code(db)
        db.execute(
            "INSERT INTO bookings "
            "(ticket_code, event_id, seat_id, buyer_name, buyer_phone, price) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (code, event_id, seat_id, name, phone, price),
        )
    return code
