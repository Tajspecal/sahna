import re
import tempfile
import unittest
from pathlib import Path

from app import create_app
from database import connect_db


class AdminPanelTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "test.db"
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-secret-key",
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
        return self.csrf_token(self.client.get("/admin/"))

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

    def test_event_and_seat_lifecycle(self):
        token = self.login()
        event_data = {
            "csrf_token": token,
            "title": "Тестовый концерт",
            "category": "Концерт",
            "venue": "Тестовый зал",
            "event_date": "2027-01-15T19:30",
            "price": "250",
        }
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
        finally:
            db.close()

        update_data = dict(event_data, title="Обновленный концерт")
        response = self.client.post(
            f"/admin/events/{event_id}/edit",
            data=update_data,
        )
        self.assertEqual(response.status_code, 303)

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

        db = connect_db(str(self.database_path))
        try:
            booking = db.execute(
                "SELECT * FROM bookings WHERE event_id = ? AND seat_id = ?",
                (event_id, seat_id),
            ).fetchone()
            self.assertEqual(booking["buyer_name"], "Алишер")
            self.assertTrue(booking["ticket_code"].startswith("SHN-"))
        finally:
            db.close()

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

        response = self.client.post(
            f"/admin/events/{event_id}/seats/{seat_id}/release",
            data={"csrf_token": token},
        )
        self.assertEqual(response.status_code, 303)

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


if __name__ == "__main__":
    unittest.main()
