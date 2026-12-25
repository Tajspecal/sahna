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
        init_db(self.app.config["DATABASE_PATH"])
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_create_app_does_not_initialize_database(self):
        database_path = Path(self.temp_dir.name) / "uninitialized.db"
        create_app({"DATABASE_PATH": str(database_path)})
        self.assertFalse(database_path.exists())

    def test_upcoming_ticketon_events_are_bookable_and_sorted(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)

        html = response.get_data(as_text=True)
        catalog_html = html.split('id="event-grid"', 1)[1]
        featured_html = html.split(
            '<div class="featured-track" id="featured-track">', 1
        )[1].split("</div>", 1)[0]
        db = connect_db(self.app.config["DATABASE_PATH"])
        try:
            poster_count = db.execute(
                "SELECT COUNT(*) FROM events WHERE poster_image IS NOT NULL AND poster_image != ''"
            ).fetchone()[0]
        finally:
            db.close()
        self.assertEqual(html.count('class="card event-card"'), 33)
        self.assertEqual(featured_html.count("data-feature-slide"), poster_count)
        self.assertEqual(catalog_html.count('href="/events/'), 33)
        self.assertNotIn('href="/event/', catalog_html)
        self.assertNotIn("Выбрать место", catalog_html)
        self.assertNotIn("Посмотреть зал", catalog_html)
        self.assertNotIn("Афиша Ticketon", catalog_html)
        self.assertNotIn("📍", catalog_html)
        self.assertNotIn('class="free', catalog_html)
        self.assertIn('class="meta"', catalog_html)
        self.assertIn('class="price">', catalog_html)
        self.assertIn("The Cat in the Hat", html)
        self.assertIn('id="popular-events"', html)
        self.assertIn('id="movie-events"', html)
        self.assertIn('id="concert-events"', html)
        self.assertNotIn('id="recommended-events"', html)
        self.assertIn("Популярное", html)
        self.assertIn("Фильмы", html)
        self.assertIn("Концерты", html)
        self.assertNotIn("Смотреть все", html)
        self.assertLess(
            html.index('class="featured"'),
            html.index('class="event-shelves"'),
        )
        self.assertLess(
            html.index('class="event-shelves"'),
            html.index('class="date-calendar"'),
        )
        self.assertLess(
            html.index('class="date-calendar"'),
            html.index('<div class="toolbar">'),
        )

        titles = [
            "National Museum of Tajikistan",
            "Contact Zoo Dushanbe",
            "NAQSH ART PARTY",
        ]
        positions = [catalog_html.index(title) for title in titles]
        db = connect_db(self.app.config["DATABASE_PATH"])
        date_by_title = {
            row["title"]: row["event_date"]
            for row in db.execute(
                "SELECT title, event_date FROM events WHERE title IN (?, ?, ?)",
                titles,
            ).fetchall()
        }
        db.close()
        expected_titles = sorted(titles, key=lambda title: date_by_title[title])
        self.assertEqual(
            [catalog_html.index(title) for title in expected_titles],
            sorted([catalog_html.index(title) for title in expected_titles]),
        )

        poster_paths = re.findall(
            r'src="/static/(uploads/posters/ticketon_[^"]+)"',
            html,
        )
        self.assertEqual(len(set(poster_paths)), 30)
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
        self.assertEqual(len(catalog_events), 30)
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

    def test_event_card_opens_details_before_seat_selection(self):
        db = connect_db(self.app.config["DATABASE_PATH"])
        try:
            event = db.execute(
                "SELECT id, title, poster_image FROM events WHERE poster_image = ?",
                ("uploads/posters/ticketon_cat_in_the_hat.jpg",),
            ).fetchone()
        finally:
            db.close()

        self.assertIsNotNone(event)
        event_id = event["id"]
        catalog_html = self.client.get("/").get_data(as_text=True)
        self.assertIn(f'href="/events/{event_id}"', catalog_html)

        response = self.client.get(f"/events/{event_id}")
        self.assertEqual(response.status_code, 200)
        detail_html = response.get_data(as_text=True)
        self.assertIn(f"<h1 id=\"event-title\">{event['title']}</h1>", detail_html)
        self.assertIn(f'/static/{event["poster_image"]}', detail_html)
        self.assertIn("О мероприятии", detail_html)
        self.assertIn(f'href="/event/{event_id}"', detail_html)
        self.assertEqual(detail_html.count(">Выбрать место</a>"), 1)

    def test_language_flags_only_appear_on_the_catalog_page(self):
        db = connect_db(self.app.config["DATABASE_PATH"])
        try:
            event = db.execute("SELECT id FROM events ORDER BY id LIMIT 1").fetchone()
            seats = fetch_seats(db, event["id"])
        finally:
            db.close()

        free_seat = next(seat for seat in seats if seat["is_booked"] == 0)
        ticket_redirect = self.client.post(
            f"/event/{event['id']}",
            data={
                "seat_id": str(free_seat["id"]),
                "buyer_name": "Покупатель",
                "buyer_phone": "+992 90 123 45 67",
            },
        )
        self.assertEqual(ticket_redirect.status_code, 303)

        responses = [
            self.client.get(f"/events/{event['id']}"),
            self.client.get(f"/event/{event['id']}"),
            self.client.get(ticket_redirect.headers["Location"]),
        ]
        catalog_html = self.client.get("/").get_data(as_text=True)
        self.assertIn('data-language-option="ru"', catalog_html)
        self.assertIn('data-language-option="tg"', catalog_html)
        self.assertIn('data-language-option="en"', catalog_html)
        self.assertEqual(catalog_html.count('class="language-flag"'), 3)

        for response in responses:
            html = response.get_data(as_text=True)
            self.assertNotIn("data-language-option=", html)
            self.assertIn("/static/js/language.js", html)

    def test_ticketon_import_is_idempotent(self):
        init_db(self.app.config["DATABASE_PATH"])
        db = connect_db(self.app.config["DATABASE_PATH"])
        try:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                33,
            )
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
