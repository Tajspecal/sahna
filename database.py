import json
import secrets
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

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
    poster_image TEXT,
    discount_percent INTEGER NOT NULL DEFAULT 0
        CHECK (discount_percent BETWEEN 0 AND 100)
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
    buyer_email  TEXT NOT NULL DEFAULT '',
    order_uuid   TEXT NOT NULL DEFAULT '',
    ticket_uuid  TEXT NOT NULL DEFAULT '',
    payment_status TEXT NOT NULL DEFAULT 'paid',
    price        INTEGER NOT NULL CHECK (price >= 0),
    checked_in_at TEXT
);

CREATE TABLE IF NOT EXISTS reservations (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    reservation_uuid TEXT NOT NULL,
    event_id     INTEGER NOT NULL REFERENCES events (id) ON DELETE CASCADE,
    seat_id      INTEGER NOT NULL UNIQUE REFERENCES seats (id) ON DELETE CASCADE,
    buyer_name   TEXT NOT NULL,
    buyer_phone  TEXT NOT NULL,
    buyer_email  TEXT NOT NULL,
    discount_percent INTEGER NOT NULL DEFAULT 0
        CHECK (discount_percent BETWEEN 0 AND 100),
    expires_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class SeatUnavailable(Exception):
    """Место уже занято или не относится к выбранному мероприятию."""


class ReservationUnavailable(Exception):
    """Временная бронь мест недоступна или истекла."""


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
    if "discount_percent" not in columns:
        db.execute(
            "ALTER TABLE events ADD COLUMN discount_percent INTEGER NOT NULL "
            "DEFAULT 0 CHECK (discount_percent BETWEEN 0 AND 100)"
        )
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
                    poster_image TEXT,
                    discount_percent INTEGER NOT NULL DEFAULT 0
                        CHECK (discount_percent BETWEEN 0 AND 100)
                )
                """
            )
            db.execute(
                """
                INSERT INTO events_new
                    (id, title, category, venue, event_date, price,
                     price_middle, price_front, duration_minutes, age_limit,
                     poster_image, discount_percent)
                SELECT id, title, category, venue, event_date, price,
                       price_middle, price_front,
                       duration_minutes, age_limit, poster_image, discount_percent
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
            reservations_table = db.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'reservations'"
            ).fetchone()
            if reservations_table and "reservation_uuid TEXT NOT NULL UNIQUE" in reservations_table["sql"]:
                db.execute("DROP TABLE reservations")
                db.execute(
                    """
                    CREATE TABLE reservations (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        reservation_uuid TEXT NOT NULL,
                        event_id INTEGER NOT NULL REFERENCES events (id) ON DELETE CASCADE,
                        seat_id INTEGER NOT NULL UNIQUE REFERENCES seats (id) ON DELETE CASCADE,
                        buyer_name TEXT NOT NULL,
                        buyer_phone TEXT NOT NULL,
                        buyer_email TEXT NOT NULL,
                        expires_at TEXT NOT NULL
                    )
                    """
                )
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_reservations_uuid "
                    "ON reservations(reservation_uuid)"
                )
            reservation_columns = {
                row["name"] for row in db.execute("PRAGMA table_info(reservations)")
            }
            if "discount_percent" not in reservation_columns:
                db.execute(
                    "ALTER TABLE reservations ADD COLUMN discount_percent "
                    "INTEGER NOT NULL DEFAULT 0 "
                    "CHECK (discount_percent BETWEEN 0 AND 100)"
                )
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
            extra_booking_columns = {
                row["name"] for row in db.execute("PRAGMA table_info(bookings)")
            }
            if "buyer_email" not in extra_booking_columns:
                db.execute("ALTER TABLE bookings ADD COLUMN buyer_email TEXT NOT NULL DEFAULT ''")
            if "order_uuid" not in extra_booking_columns:
                db.execute("ALTER TABLE bookings ADD COLUMN order_uuid TEXT NOT NULL DEFAULT ''")
            if "ticket_uuid" not in extra_booking_columns:
                db.execute("ALTER TABLE bookings ADD COLUMN ticket_uuid TEXT NOT NULL DEFAULT ''")
            if "payment_status" not in extra_booking_columns:
                db.execute("ALTER TABLE bookings ADD COLUMN payment_status TEXT NOT NULL DEFAULT 'paid'")
            if "checked_in_at" not in extra_booking_columns:
                db.execute("ALTER TABLE bookings ADD COLUMN checked_in_at TEXT")

            for booking in db.execute(
                "SELECT id, ticket_uuid FROM bookings WHERE ticket_uuid = ''"
            ).fetchall():
                db.execute(
                    "UPDATE bookings SET ticket_uuid = ?, order_uuid = COALESCE(NULLIF(order_uuid, ''), ?) "
                    "WHERE id = ?",
                    (str(uuid4()), str(uuid4()), booking["id"]),
                )
            db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_bookings_ticket_uuid "
                "ON bookings(ticket_uuid)"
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


def set_event_discount(db, event_id, discount_percent):
    with transaction(db):
        updated = db.execute(
            "UPDATE events SET discount_percent = ? WHERE id = ?",
            (discount_percent, event_id),
        )
        if updated.rowcount != 1:
            return 0
        available = db.execute(
            """
            SELECT COUNT(*)
            FROM seats AS s
            WHERE s.event_id = ? AND s.is_booked = 0
              AND NOT EXISTS (
                  SELECT 1 FROM reservations AS r
                  WHERE r.seat_id = s.id AND r.expires_at > datetime('now')
              )
            """,
            (event_id,),
        ).fetchone()[0]
    return available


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
        SELECT s.id, s.row_num, s.seat_num,
               CASE WHEN s.is_booked = 1 OR r.id IS NOT NULL THEN 1 ELSE 0 END AS is_booked,
               e.venue, e.price AS back_price, e.price_middle, e.price_front,
               e.discount_percent
        FROM seats AS s
        JOIN events AS e ON e.id = s.event_id
        LEFT JOIN reservations AS r
          ON r.seat_id = s.id AND r.expires_at > datetime('now')
        WHERE s.event_id = ?
        ORDER BY s.row_num, s.seat_num
        """,
        (event_id,),
    ).fetchall()
    seats = []
    for row in rows:
        seat = dict(row)
        base_price = seat_price_for_row(
            seat.pop("back_price"),
            seat.pop("price_middle"),
            seat.pop("price_front"),
            seat["row_num"],
            seat["venue"],
        )
        seat["price"] = discounted_seat_price(base_price, seat["discount_percent"])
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


def discounted_seat_price(price, discount_percent):
    return (price * (100 - discount_percent) + 50) // 100


def generate_ticket_code(db):
    while True:
        code = "SHN-" + "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
        exists = db.execute(
            "SELECT 1 FROM bookings WHERE ticket_code = ?", (code,)
        ).fetchone()
        if not exists:
            return code


def check_in_ticket(db, event_id, ticket_identifier):
    with transaction(db):
        booking_columns = {
            row["name"] for row in db.execute("PRAGMA table_info(bookings)")
        }
        if "checked_in_at" not in booking_columns:
            db.execute("ALTER TABLE bookings ADD COLUMN checked_in_at TEXT")

        ticket = db.execute(
            """
            SELECT b.id, b.event_id, b.ticket_code, b.checked_in_at,
                   b.buyer_name, e.title AS event_title, e.event_date,
                   s.row_num, s.seat_num
            FROM bookings AS b
            JOIN events AS e ON e.id = b.event_id
            JOIN seats AS s ON s.id = b.seat_id
            WHERE b.ticket_code = ? COLLATE NOCASE
               OR b.ticket_uuid = ? COLLATE NOCASE
            """,
            (ticket_identifier, ticket_identifier),
        ).fetchone()
        if ticket is None:
            return {"status": "not_found"}
        ticket_details = {
            key: ticket[key]
            for key in (
                "ticket_code",
                "buyer_name",
                "event_title",
                "event_date",
                "row_num",
                "seat_num",
                "checked_in_at",
            )
        }
        if ticket["event_id"] != event_id:
            return {"status": "wrong_event", "ticket": ticket_details}
        if ticket["checked_in_at"] is not None:
            return {"status": "used", "ticket": ticket_details}

        db.execute(
            "UPDATE bookings SET checked_in_at = datetime('now') "
            "WHERE id = ? AND checked_in_at IS NULL",
            (ticket["id"],),
        )
        ticket_details["checked_in_at"] = db.execute(
            "SELECT checked_in_at FROM bookings WHERE id = ?",
            (ticket["id"],),
        ).fetchone()["checked_in_at"]
        return {"status": "valid", "ticket": ticket_details}


def undo_ticket_check_in(db, event_id, ticket_code):
    with transaction(db):
        cursor = db.execute(
            """
            UPDATE bookings
            SET checked_in_at = NULL
            WHERE event_id = ? AND ticket_code = ? COLLATE NOCASE
              AND checked_in_at IS NOT NULL
            """,
            (event_id, ticket_code),
        )
    return cursor.rowcount == 1


def reserve_seats(db, event_id, seat_ids, name, phone, email):
    with transaction(db):
        db.execute("DELETE FROM reservations WHERE expires_at <= datetime('now')")
        unique_seat_ids = list(dict.fromkeys(seat_ids))
        if not unique_seat_ids:
            raise SeatUnavailable

        placeholders = ",".join("?" for _ in unique_seat_ids)
        seats = db.execute(
            f"""
            SELECT s.id, s.row_num, s.seat_num, s.is_booked,
                   r.id AS reservation_id,
                   e.venue, e.price AS back_price,
                   e.price_middle, e.price_front, e.discount_percent
            FROM seats AS s
            JOIN events AS e ON e.id = s.event_id
            LEFT JOIN reservations AS r
              ON r.seat_id = s.id AND r.expires_at > datetime('now')
            WHERE s.event_id = ? AND s.id IN ({placeholders})
            """,
            [event_id, *unique_seat_ids],
        ).fetchall()

        if len(seats) != len(unique_seat_ids):
            raise SeatUnavailable
        if any(seat["is_booked"] or seat["reservation_id"] for seat in seats):
            raise SeatUnavailable

        reservation_uuid = str(uuid4())
        expires_at = (
            datetime.now(timezone.utc) + timedelta(minutes=10)
        ).strftime("%Y-%m-%d %H:%M:%S")
        reserved = []
        total = 0
        for seat in seats:
            base_price = seat_price_for_row(
                seat["back_price"],
                seat["price_middle"],
                seat["price_front"],
                seat["row_num"],
                seat["venue"],
            )
            price = discounted_seat_price(base_price, seat["discount_percent"])
            total += price
            db.execute(
                """
                INSERT INTO reservations
                    (reservation_uuid, event_id, seat_id, buyer_name,
                     buyer_phone, buyer_email, discount_percent, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    reservation_uuid,
                    event_id,
                    seat["id"],
                    name,
                    phone,
                    email,
                    seat["discount_percent"],
                    expires_at,
                ),
            )
            reserved.append({
                "seat_id": seat["id"],
                "row_num": seat["row_num"],
                "seat_num": seat["seat_num"],
                "price": price,
                "discount_percent": seat["discount_percent"],
            })
    return {
        "reservation_uuid": reservation_uuid,
        "expires_at": expires_at,
        "total": total,
        "seats": reserved,
    }


def fetch_reservation(db, reservation_uuid):
    rows = db.execute(
        """
        SELECT r.reservation_uuid, r.event_id, r.seat_id,
               r.buyer_name, r.buyer_phone, r.buyer_email, r.expires_at,
               s.row_num, s.seat_num, e.title, e.event_date, e.venue,
               e.price AS back_price, e.price_middle, e.price_front,
               r.discount_percent
        FROM reservations AS r
        JOIN seats AS s ON s.id = r.seat_id
        JOIN events AS e ON e.id = r.event_id
        WHERE r.reservation_uuid = ? AND r.expires_at > datetime('now')
        ORDER BY s.row_num, s.seat_num
        """,
        (reservation_uuid,),
    ).fetchall()
    if not rows:
        return None

    seats = []
    total = 0
    for row in rows:
        base_price = seat_price_for_row(
            row["back_price"],
            row["price_middle"],
            row["price_front"],
            row["row_num"],
            row["venue"],
        )
        price = discounted_seat_price(base_price, row["discount_percent"])
        total += price
        seats.append({
            "seat_id": row["seat_id"],
            "row_num": row["row_num"],
            "seat_num": row["seat_num"],
            "price": price,
        })
    event = rows[0]
    return {
        "reservation_uuid": reservation_uuid,
        "event_id": event["event_id"],
        "event_title": event["title"],
        "event_date": event["event_date"],
        "buyer_name": event["buyer_name"],
        "buyer_phone": event["buyer_phone"],
        "buyer_email": event["buyer_email"],
        "expires_at": event["expires_at"],
        "total": total,
        "seats": seats,
    }


def complete_reservation(db, reservation_uuid):
    with transaction(db):
        reservations = db.execute(
            """
            SELECT r.*, s.is_booked
            FROM reservations AS r
            JOIN seats AS s ON s.id = r.seat_id
            WHERE r.reservation_uuid = ? AND r.expires_at > datetime('now')
            """,
            (reservation_uuid,),
        ).fetchall()
        if not reservations:
            raise ReservationUnavailable
        if any(row["is_booked"] for row in reservations):
            raise SeatUnavailable

        event_id = reservations[0]["event_id"]
        buyer_name = reservations[0]["buyer_name"]
        buyer_phone = reservations[0]["buyer_phone"]
        buyer_email = reservations[0]["buyer_email"]
        order_uuid = str(uuid4())
        tickets = []

        for reservation in reservations:
            updated = db.execute(
                """
                UPDATE seats SET is_booked = 1
                WHERE id = ? AND event_id = ? AND is_booked = 0
                """,
                (reservation["seat_id"], event_id),
            )
            if updated.rowcount != 1:
                raise SeatUnavailable

            seat = db.execute(
                """
                SELECT s.row_num, s.seat_num, e.venue,
                       e.price AS back_price, e.price_middle, e.price_front
                FROM seats AS s
                JOIN events AS e ON e.id = s.event_id
                WHERE s.id = ? AND s.event_id = ?
                """,
                (reservation["seat_id"], event_id),
            ).fetchone()
            base_price = seat_price_for_row(
                seat["back_price"],
                seat["price_middle"],
                seat["price_front"],
                seat["row_num"],
                seat["venue"],
            )
            price = discounted_seat_price(
                base_price,
                reservation["discount_percent"],
            )
            ticket_code = generate_ticket_code(db)
            ticket_uuid = str(uuid4())
            db.execute(
                """
                INSERT INTO bookings
                    (ticket_code, event_id, seat_id, buyer_name, buyer_phone,
                     buyer_email, order_uuid, ticket_uuid, payment_status, price)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'paid', ?)
                """,
                (
                    ticket_code,
                    event_id,
                    reservation["seat_id"],
                    buyer_name,
                    buyer_phone,
                    buyer_email,
                    order_uuid,
                    ticket_uuid,
                    price,
                ),
            )
            tickets.append({
                "ticket_uuid": ticket_uuid,
                "ticket_code": ticket_code,
                "seat_id": reservation["seat_id"],
                "row_num": seat["row_num"],
                "seat_num": seat["seat_num"],
                "price": price,
            })

        db.execute(
            "DELETE FROM reservations WHERE reservation_uuid = ?",
            (reservation_uuid,),
        )
    return {
        "order_uuid": order_uuid,
        "event_id": event_id,
        "buyer_name": buyer_name,
        "buyer_phone": buyer_phone,
        "buyer_email": buyer_email,
        "total": sum(ticket["price"] for ticket in tickets),
        "tickets": tickets,
    }


def book_seat(db, event_id, seat_id, name, phone, email=""):
    with transaction(db):
        updated = db.execute(
            """
            UPDATE seats SET is_booked = 1
            WHERE id = ? AND event_id = ? AND is_booked = 0
              AND NOT EXISTS (
                  SELECT 1 FROM reservations AS r
                  WHERE r.seat_id = seats.id AND r.expires_at > datetime('now')
              )
            """,
            (seat_id, event_id),
        )
        if updated.rowcount != 1:
            raise SeatUnavailable

        seat = db.execute(
            """
            SELECT s.row_num, e.venue, e.price AS back_price,
                   e.price_middle, e.price_front, e.discount_percent
            FROM seats AS s
            JOIN events AS e ON e.id = s.event_id
            WHERE s.id = ? AND s.event_id = ?
            """,
            (seat_id, event_id),
        ).fetchone()
        base_price = seat_price_for_row(
            seat["back_price"],
            seat["price_middle"],
            seat["price_front"],
            seat["row_num"],
            seat["venue"],
        )
        price = discounted_seat_price(base_price, seat["discount_percent"])
        code = generate_ticket_code(db)
        ticket_uuid = str(uuid4())
        db.execute(
            """
            INSERT INTO bookings
                (ticket_code, event_id, seat_id, buyer_name, buyer_phone, buyer_email,
                 order_uuid, ticket_uuid, price)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                code, event_id, seat_id, name, phone, email,
                str(uuid4()), ticket_uuid, price,
            ),
        )
    return code
