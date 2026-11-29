import json
import re
import tempfile
import unittest
from pathlib import Path

from app import create_app
from config import DEFAULT_VENUE, KOHISURUSH_VENUE
from database import connect_db, fetch_seats, init_db


class TicketonCatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-secret-key-for-session-signing",
                "ADMIN_USERNAME": "admin",
                "ADMIN_PASSWORD": "correct-password",
                "DATABASE_PATH": str(Path(self.temp_dir.name) / "test.db"),
            }
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_upcoming_ticketon_events_are_bookable_and_sorted(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)

        html = response.get_data(as_text=True)
        self.assertEqual(html.count('class="card event-card"'), 19)
        self.assertEqual(html.count("Афиша Ticketon"), 16)
        self.assertEqual(html.count('href="/event/'), 19)
        self.assertEqual(html.count(">Выбрать место</a>"), 19)
        self.assertIn("The Cat in the Hat", html)

        positions = [
            html.index("National Museum of Tajikistan"),
            html.index("Contact Zoo Dushanbe"),
            html.index("NAQSH ART PARTY"),
            html.index("Anna Egoyan in Dushanbe"),
            html.index("TARONA MUSIC AWARD 2026"),
        ]
        self.assertEqual(positions, sorted(positions))

        poster_paths = re.findall(
            r'src="/static/(uploads/posters/ticketon_[^"]+)"',
            html,
        )
        self.assertEqual(len(set(poster_paths)), 16)
        self.assertTrue(
            all(
                (Path(self.app.root_path) / "static" / poster_path).is_file()
                for poster_path in poster_paths
            )
        )

    def test_ticketon_events_use_both_available_venues(self):
        catalog_path = Path(__file__).resolve().parents[1] / "ticketon_events.json"
        with catalog_path.open(encoding="utf-8") as file:
            catalog_events = json.load(file)

        venues = {event["venue"] for event in catalog_events}
        self.assertEqual(len(catalog_events), 16)
        self.assertEqual(venues, {DEFAULT_VENUE, KOHISURUSH_VENUE})

    def test_ticketon_event_has_a_working_local_seat_page(self):
        db = connect_db(self.app.config["DATABASE_PATH"])
        try:
            event = db.execute(
                "SELECT id FROM events WHERE poster_image = ?",
                ("uploads/posters/ticketon_cat_in_the_hat.jpg",),
            ).fetchone()
            self.assertIsNotNone(event)
            event_id = event["id"]
            seats = fetch_seats(db, event_id)
        finally:
            db.close()

        self.assertTrue(seats)
        response = self.client.get(f"/event/{event_id}")
        self.assertEqual(response.status_code, 200)
        self.assertIn("The Cat in the Hat", response.get_data(as_text=True))

        response = self.client.post(
            f"/event/{event_id}",
            data={
                "seat_id": str(seats[0]["id"]),
                "buyer_name": "Покупатель",
                "buyer_phone": "+992 90 123 45 67",
            },
        )
        self.assertEqual(response.status_code, 303)
        ticket_response = self.client.get(response.headers["Location"])
        self.assertEqual(ticket_response.status_code, 200)
        self.assertIn("The Cat in the Hat", ticket_response.get_data(as_text=True))

    def test_ticketon_import_is_idempotent(self):
        init_db(self.app.config["DATABASE_PATH"])
        db = connect_db(self.app.config["DATABASE_PATH"])
        try:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                19,
            )
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
