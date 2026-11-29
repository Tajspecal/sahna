import re
import sqlite3
import tempfile
import unittest
from pathlib import Path

from app import create_app
from config import DEFAULT_VENUE
from database import connect_db, delete_event, fetch_seats, init_db


class AdminPanelTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "test.db"
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-secret-key-for-session-signing",
                "ADMIN_USERNAME": "admin",
                "ADMIN_PASSWORD": "correct-password",
                "DATABASE_PATH": str(self.database_path),
            }
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def csrf_token(self, response):
        match = re.search(
            r'name="csrf_token" value="([^"]+)"',
            response.get_data(as_text=True),
        )
        self.assertIsNotNone(match)
        return match.group(1)

    def login(self):
        response = self.client.get("/admin/login")
        token = self.csrf_token(response)
        response = self.client.post(
            "/admin/login",
            data={
                "csrf_token": token,
                "username": "admin",
                "password": "correct-password",
            },
        )
        self.assertEqual(response.status_code, 303)
        dashboard = self.client.get("/admin/")
        self.assertNotIn(
            "Места и владельцы билетов",
            dashboard.get_data(as_text=True),
        )
        dashboard_html = dashboard.get_data(as_text=True)
        self.assertIn("Показать 2D-схему зала", dashboard_html)
        self.assertIn("Музеи и выставки", dashboard_html)
        self.assertIn("Для детей", dashboard_html)
        self.assertEqual(dashboard_html.count('name="venue"'), 1)
        self.assertIn(
            f'<option value="{DEFAULT_VENUE}" selected>{DEFAULT_VENUE}</option>',
            dashboard_html,
        )
        self.assertIn('name="price_middle"', dashboard_html)
        self.assertIn('name="price_front"', dashboard_html)
        self.assertEqual(
            dashboard_html.count('class="seat-cell seat-cell--free"'),
            1200,
        )
        return self.csrf_token(dashboard)

    def test_admin_requires_login_and_csrf(self):
        response = self.client.get("/admin/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/admin/login")

        response = self.client.get("/admin/login")
        response = self.client.post(
            "/admin/login",
            data={
                "csrf_token": self.csrf_token(response),
                "username": "admin",
                "password": "wrong-password",
            },
        )
        self.assertEqual(response.status_code, 401)

        token = self.login()
        response = self.client.post(
            "/admin/events",
            data={"title": "Без токена"},
        )
        self.assertEqual(response.status_code, 400)

    def test_weak_admin_configuration_is_rejected(self):
        self.app.config["ADMIN_PASSWORD"] = "abc"
        response = self.client.get("/admin/login")
        self.assertEqual(response.status_code, 503)

        self.app.config["ADMIN_PASSWORD"] = "four"
        response = self.client.get("/admin/login")
        self.assertEqual(response.status_code, 200)

    def test_public_catalog_and_event_page_still_render(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Каталог мероприятий", response.get_data(as_text=True))

        response = self.client.get("/event/1")
        self.assertEqual(response.status_code, 200)

    def test_event_and_seat_lifecycle(self):
        token = self.login()
        event_data = {
            "csrf_token": token,
            "title": "Тестовый концерт",
            "category": "Кино",
            "venue": DEFAULT_VENUE,
            "event_date": "2027-01-15T19:30",
            "price": "250",
            "price_middle": "350",
            "price_front": "450",
            "duration_minutes": "120",
            "age_limit": "6",
        }
        invalid_prices = dict(event_data, price_middle="200")
        response = self.client.post("/admin/events", data=invalid_prices)
        self.assertEqual(response.status_code, 302)
        self.assertIn("Цена задних рядов", self.client.get("/admin/").get_data(as_text=True))

        response = self.client.post("/admin/events", data=event_data)
        self.assertEqual(response.status_code, 303)

        db = connect_db(str(self.database_path))
        try:
            event = db.execute(
                "SELECT * FROM events WHERE title = ?",
                ("Тестовый концерт",),
            ).fetchone()
            self.assertIsNotNone(event)
            event_id = event["id"]
            self.assertEqual(event["venue"], DEFAULT_VENUE)
            self.assertEqual(event["price"], 250)
            self.assertEqual(event["price_middle"], 350)
            self.assertEqual(event["price_front"], 450)
            self.assertEqual(event["duration_minutes"], 120)
            self.assertEqual(event["age_limit"], 6)
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM seats WHERE event_id = ?",
                    (event_id,),
                ).fetchone()[0],
                400,
            )
            seat_id = db.execute(
                "SELECT id FROM seats WHERE event_id = ? AND row_num = 1 "
                "AND seat_num = 1",
                (event_id,),
            ).fetchone()["id"]
            seat_prices = fetch_seats(db, event_id)
            self.assertEqual(
                next(seat["price"] for seat in seat_prices if seat["row_num"] == 1),
                450,
            )
            self.assertEqual(
                next(seat["price"] for seat in seat_prices if seat["row_num"] == 8),
                350,
            )
            self.assertEqual(
                next(seat["price"] for seat in seat_prices if seat["row_num"] == 15),
                250,
            )
        finally:
            db.close()

        update_data = dict(event_data, title="Обновленный концерт")
        response = self.client.post(
            f"/admin/events/{event_id}/edit",
            data=update_data,
        )
        self.assertEqual(response.status_code, 303)
        db = connect_db(str(self.database_path))
        try:
            self.assertIsNotNone(
                db.execute(
                    "SELECT id FROM events WHERE id = ? AND title = ?",
                    (event_id, "Обновленный концерт"),
                ).fetchone()
            )
        finally:
            db.close()

        assign_data = {
            "csrf_token": token,
            "seat_id": str(seat_id),
            "buyer_name": "Алишер",
            "buyer_phone": "+992 90 123 45 67",
        }
        response = self.client.post(
            f"/admin/events/{event_id}/seats",
            data=assign_data,
        )
        self.assertEqual(response.status_code, 303)
        dashboard_html = self.client.get("/admin/").get_data(as_text=True)
        self.assertIn('class="seat-cell seat-cell--booked"', dashboard_html)
        self.assertIn("Алишер", dashboard_html)

        db = connect_db(str(self.database_path))
        try:
            booking = db.execute(
                "SELECT * FROM bookings WHERE event_id = ? AND seat_id = ?",
                (event_id, seat_id),
            ).fetchone()
            self.assertEqual(booking["buyer_name"], "Алишер")
            self.assertTrue(booking["ticket_code"].startswith("SHN-"))
            self.assertEqual(booking["price"], 450)
            ticket_code = booking["ticket_code"]
        finally:
            db.close()

        changed_prices = dict(
            event_data,
            title="Обновленный концерт",
            price="300",
            price_middle="400",
            price_front="500",
        )
        response = self.client.post(
            f"/admin/events/{event_id}/edit",
            data=changed_prices,
        )
        self.assertEqual(response.status_code, 303)

        response = self.client.get(f"/ticket/{ticket_code}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertIn("450 сомони", response.get_data(as_text=True))
        self.assertIn("2 ч", response.get_data(as_text=True))
        self.assertIn("6+", response.get_data(as_text=True))

        owner_data = {
            "csrf_token": token,
            "buyer_name": "Фаррух",
            "buyer_phone": "+992 90 987 65 43",
        }
        response = self.client.post(
            f"/admin/events/{event_id}/seats/{seat_id}/owner",
            data=owner_data,
        )
        self.assertEqual(response.status_code, 303)
        db = connect_db(str(self.database_path))
        try:
            owner = db.execute(
                "SELECT buyer_name FROM bookings WHERE event_id = ? AND seat_id = ?",
                (event_id, seat_id),
            ).fetchone()
            self.assertEqual(owner["buyer_name"], "Фаррух")
        finally:
            db.close()

        response = self.client.post(
            f"/admin/events/{event_id}/seats/{seat_id}/release",
            data={"csrf_token": token},
        )
        self.assertEqual(response.status_code, 303)
        self.assertEqual(
            self.client.get(f"/ticket/{ticket_code}").status_code,
            404,
        )

        response = self.client.post(
            f"/admin/events/{event_id}/seats",
            data=assign_data,
        )
        self.assertEqual(response.status_code, 303)
        response = self.client.post(
            f"/admin/events/{event_id}/delete",
            data={"csrf_token": token},
        )
        self.assertEqual(response.status_code, 303)

        db = connect_db(str(self.database_path))
        try:
            self.assertIsNone(
                db.execute(
                    "SELECT id FROM events WHERE id = ?",
                    (event_id,),
                ).fetchone()
            )
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM bookings WHERE event_id = ?",
                    (event_id,),
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM seats WHERE event_id = ?",
                    (event_id,),
                ).fetchone()[0],
                0,
            )
        finally:
            db.close()

    def test_deleting_all_events_does_not_restore_demo_data(self):
        db = connect_db(str(self.database_path))
        try:
            event_ids = [
                row["id"] for row in db.execute("SELECT id FROM events")
            ]
            for event_id in event_ids:
                self.assertTrue(delete_event(db, event_id))
        finally:
            db.close()

        init_db(str(self.database_path))
        db = connect_db(str(self.database_path))
        try:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                0,
            )
        finally:
            db.close()

    def test_existing_bookings_keep_their_paid_price_after_migration(self):
        legacy_path = Path(self.temp_dir.name) / "legacy.db"
        legacy = sqlite3.connect(legacy_path)
        legacy.executescript(
            """
            CREATE TABLE events (
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                category TEXT NOT NULL CHECK (category IN ('Концерт', 'Театр')),
                venue TEXT NOT NULL,
                event_date TEXT NOT NULL,
                price INTEGER NOT NULL CHECK (price >= 0)
            );
            CREATE TABLE seats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
                row_num INTEGER NOT NULL,
                seat_num INTEGER NOT NULL,
                is_booked INTEGER NOT NULL DEFAULT 0,
                UNIQUE(event_id, row_num, seat_num)
            );
            CREATE TABLE bookings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticket_code TEXT NOT NULL UNIQUE,
                event_id INTEGER NOT NULL REFERENCES events(id),
                seat_id INTEGER NOT NULL UNIQUE REFERENCES seats(id),
                buyer_name TEXT NOT NULL,
                buyer_phone TEXT NOT NULL
            );
            INSERT INTO events VALUES
                (1, 'Старое событие', 'Концерт', 'Старая площадка',
                 '2027-01-15 19:30', 200);
            INSERT INTO seats VALUES (1, 1, 1, 1, 1);
            INSERT INTO bookings VALUES
                (1, 'SHN-OLD123', 1, 1, 'Покупатель', '+992 90 123 45 67');
            """
        )
        legacy.close()

        init_db(str(legacy_path))
        db = connect_db(str(legacy_path))
        try:
            booking = db.execute(
                "SELECT price FROM bookings WHERE ticket_code = 'SHN-OLD123'"
            ).fetchone()
            event = db.execute("SELECT venue FROM events WHERE id = 1").fetchone()
            legacy_prices = fetch_seats(db, 1)
            self.assertEqual(booking["price"], 200)
            self.assertEqual(event["venue"], DEFAULT_VENUE)
            self.assertEqual(
                next(seat["price"] for seat in legacy_prices if seat["row_num"] == 15),
                200,
            )
            self.assertEqual(
                next(seat["price"] for seat in legacy_prices if seat["row_num"] == 8),
                300,
            )
            self.assertEqual(
                next(seat["price"] for seat in legacy_prices if seat["row_num"] == 1),
                400,
            )
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
