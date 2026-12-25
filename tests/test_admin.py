import base64
from io import BytesIO
import json
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import create_app
from config import DEFAULT_VENUE, KOHISURUSH_VENUE, VENUE_LAYOUTS
from database import (
    connect_db,
    book_seat,
    complete_reservation,
    delete_event,
    ensure_halls,
    fetch_seats,
    fetch_reservation,
    init_db,
    reserve_seats,
    seat_price_tier_for_row,
)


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
        init_db(str(self.database_path))
        self.app.static_folder = str(self.database_path.parent / "static")
        self.app.config["POSTER_UPLOAD_FOLDER"] = str(
            Path(self.app.static_folder) / "uploads" / "posters"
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
        self.assertIn("/static/vendor/jsQR.js", dashboard_html)
        self.assertIn("Проверить билет / QR-код", dashboard_html)
        self.assertEqual(
            dashboard_html.count("data-ticket-check>"),
            dashboard_html.count('<article class="event-row">'),
        )
        self.assertIn("Показать 2D-схему зала", dashboard_html)
        self.assertIn("Музеи и выставки", dashboard_html)
        self.assertIn("Для детей", dashboard_html)
        self.assertIn(
            f'<option value="{KOHISURUSH_VENUE}"',
            dashboard_html,
        )
        self.assertEqual(dashboard_html.count('name="venue"'), 1)
        self.assertIn(
            f'<option value="{DEFAULT_VENUE}" selected>{DEFAULT_VENUE}</option>',
            dashboard_html,
        )
        self.assertIn('name="price_middle"', dashboard_html)
        self.assertIn('name="price_front"', dashboard_html)
        self.assertIn('name="poster_image"', dashboard_html)
        self.assertIn('enctype="multipart/form-data"', dashboard_html)
        db = connect_db(str(self.database_path))
        try:
            expected_seats = db.execute(
                "SELECT COUNT(*) FROM seats WHERE is_booked = 0"
            ).fetchone()[0]
            expected_aisles = sum(
                VENUE_LAYOUTS[row["venue"]]["split_rows"]
                or len(VENUE_LAYOUTS[row["venue"]]["row_seat_counts"])
                for row in db.execute("SELECT venue FROM events")
            )
        finally:
            db.close()
        self.assertEqual(
            dashboard_html.count("seat-cell--price-colored"),
            expected_seats,
        )
        self.assertEqual(
            dashboard_html.count('class="seat-map-aisle"'),
            expected_aisles,
        )
        self.assertIn("seat-map-cells--continuous", dashboard_html)
        self.assertIn("seat-map-row--cross-aisle", dashboard_html)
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

    def test_ticket_check_in_accepts_valid_code_and_rejects_reuse(self):
        token = self.login()
        db = connect_db(str(self.database_path))
        try:
            seat = db.execute(
                "SELECT s.id, s.event_id FROM seats AS s "
                "WHERE s.is_booked = 0 ORDER BY s.id LIMIT 1"
            ).fetchone()
            ticket_code = book_seat(
                db, seat["event_id"], seat["id"], "Алишер", "+992 90 123 45 67"
            )
            event_id = seat["event_id"]
            ticket_uuid = "123e4567-e89b-12d3-a456-426614174000"
            db.execute(
                "UPDATE bookings SET ticket_uuid = ? WHERE ticket_code = ?",
                (ticket_uuid, ticket_code),
            )
            db.execute("ALTER TABLE bookings DROP COLUMN checked_in_at")
        finally:
            db.close()

        valid_response = self.client.post(
            f"/admin/events/{event_id}/tickets/check",
            data={
                "csrf_token": token,
                "ticket_code": f"https://tickets.example/ticket/{ticket_uuid}",
            },
            headers={"Accept": "application/json"},
        )
        self.assertEqual(
            valid_response.status_code,
            200,
            valid_response.get_data(as_text=True),
        )
        self.assertEqual(valid_response.json["status"], "valid")
        self.assertIn("отмечен", valid_response.json["message"])
        db = connect_db(str(self.database_path))
        try:
            booking_columns = {
                row["name"] for row in db.execute("PRAGMA table_info(bookings)")
            }
            self.assertIn("checked_in_at", booking_columns)
        finally:
            db.close()

        repeat_response = self.client.post(
            f"/admin/events/{event_id}/tickets/check",
            data={"csrf_token": token, "ticket_code": ticket_code},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(repeat_response.status_code, 200)
        self.assertEqual(repeat_response.json["status"], "used")
        self.assertIn("уже использован", repeat_response.json["message"])

        missing_response = self.client.post(
            f"/admin/events/{event_id}/tickets/check",
            data={"csrf_token": token, "ticket_code": "SHN-UNKNOWN"},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(missing_response.status_code, 200)
        self.assertEqual(missing_response.json["status"], "not_found")

    def test_ticket_check_in_shows_result_for_regular_form_submission(self):
        token = self.login()
        db = connect_db(str(self.database_path))
        try:
            seat = db.execute(
                "SELECT id, event_id FROM seats "
                "WHERE is_booked = 0 ORDER BY id LIMIT 1"
            ).fetchone()
            ticket_code = book_seat(
                db, seat["event_id"], seat["id"], "Алишер", "+992 90 123 45 67"
            )
        finally:
            db.close()

        response = self.client.post(
            f"/admin/events/{seat['event_id']}/tickets/check",
            data={"csrf_token": token, "ticket_code": ticket_code},
        )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["Location"], "/admin/")
        dashboard = self.client.get(response.headers["Location"])
        self.assertIn("Билет действителен. Вход отмечен.", dashboard.get_data(as_text=True))

    def test_dashboard_lists_checked_in_tickets(self):
        token = self.login()
        db = connect_db(str(self.database_path))
        try:
            seat = db.execute(
                "SELECT id, event_id FROM seats "
                "WHERE is_booked = 0 ORDER BY id LIMIT 1"
            ).fetchone()
            ticket_code = book_seat(
                db, seat["event_id"], seat["id"], "Алишер", "+992 90 123 45 67"
            )
        finally:
            db.close()

        response = self.client.post(
            f"/admin/events/{seat['event_id']}/tickets/check",
            data={"csrf_token": token, "ticket_code": ticket_code},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["status"], "valid")
        self.assertTrue(response.json["ticket"]["checked_in_at"])

        dashboard = self.client.get("/admin/")
        dashboard_html = dashboard.get_data(as_text=True)
        self.assertIn(ticket_code, dashboard_html)
        self.assertIn("Алишер", dashboard_html)
        self.assertIn('data-ticket-check-count>1</span>', dashboard_html)
        self.assertIn('data-ticket-undo', dashboard_html)

    def test_checked_in_ticket_can_be_undone_and_checked_again(self):
        token = self.login()
        db = connect_db(str(self.database_path))
        try:
            seat = db.execute(
                "SELECT id, event_id FROM seats "
                "WHERE is_booked = 0 ORDER BY id LIMIT 1"
            ).fetchone()
            ticket_code = book_seat(
                db, seat["event_id"], seat["id"], "Алишер", "+992 90 123 45 67"
            )
        finally:
            db.close()

        check_url = f"/admin/events/{seat['event_id']}/tickets/check"
        undo_url = f"{check_url}/undo"
        first_check = self.client.post(
            check_url,
            data={"csrf_token": token, "ticket_code": ticket_code},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(first_check.json["status"], "valid")

        undo_response = self.client.post(
            undo_url,
            data={"csrf_token": token, "ticket_code": ticket_code},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(undo_response.status_code, 200)
        self.assertIn("отменена", undo_response.json["message"])

        db = connect_db(str(self.database_path))
        try:
            check_in_time = db.execute(
                "SELECT checked_in_at FROM bookings WHERE ticket_code = ?",
                (ticket_code,),
            ).fetchone()["checked_in_at"]
        finally:
            db.close()
        self.assertIsNone(check_in_time)

        second_check = self.client.post(
            check_url,
            data={"csrf_token": token, "ticket_code": ticket_code},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(second_check.status_code, 200)
        self.assertEqual(second_check.json["status"], "valid")

    def test_admin_can_assign_a_seat_and_receive_ticket_qr(self):
        token = self.login()
        db = connect_db(str(self.database_path))
        try:
            seat = db.execute(
                "SELECT id, event_id FROM seats "
                "WHERE is_booked = 0 ORDER BY id LIMIT 1"
            ).fetchone()
        finally:
            db.close()

        invalid_email_response = self.client.post(
            f"/admin/events/{seat['event_id']}/seats",
            data={
                "csrf_token": token,
                "seat_id": seat["id"],
                "buyer_name": "Алишер",
                "buyer_phone": "+992 90 123 45 67",
                "buyer_email": "not-an-email",
            },
            headers={"Accept": "application/json"},
        )
        self.assertEqual(invalid_email_response.status_code, 400)

        with patch("admin.send_ticket_email") as send_ticket_email:
            response = self.client.post(
                f"/admin/events/{seat['event_id']}/seats",
                data={
                    "csrf_token": token,
                    "seat_id": seat["id"],
                    "buyer_name": "Алишер",
                    "buyer_phone": "+992 90 123 45 67",
                    "buyer_email": "alisher@example.com",
                },
                headers={"Accept": "application/json"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json["ticket_code"].startswith("SHN-"))
        self.assertEqual(response.json["buyer_email"], "alisher@example.com")
        self.assertTrue(response.json["email_sent"])
        self.assertEqual(response.json["row_num"], 1)
        self.assertEqual(response.json["seat_num"], 1)
        send_ticket_email.assert_called_once()
        self.assertEqual(send_ticket_email.call_args.args[0], "alisher@example.com")
        self.assertEqual(
            send_ticket_email.call_args.args[2]["tickets"][0]["ticket_uuid"],
            response.json["ticket_uuid"],
        )
        db = connect_db(str(self.database_path))
        try:
            booking = db.execute(
                "SELECT buyer_email FROM bookings WHERE ticket_code = ?",
                (response.json["ticket_code"],),
            ).fetchone()
            self.assertEqual(booking["buyer_email"], "alisher@example.com")
        finally:
            db.close()
        qr_response = self.client.get(response.json["qr_url"])
        self.assertEqual(qr_response.status_code, 200)
        self.assertEqual(qr_response.mimetype, "image/png")
        self.assertEqual(self.client.get(response.json["ticket_url"]).status_code, 200)

    def test_ticket_is_kept_if_email_delivery_fails(self):
        token = self.login()
        db = connect_db(str(self.database_path))
        try:
            seat = db.execute(
                "SELECT id, event_id FROM seats "
                "WHERE is_booked = 0 ORDER BY id LIMIT 1"
            ).fetchone()
        finally:
            db.close()

        with patch("admin.send_ticket_email", side_effect=RuntimeError("SMTP unavailable")):
            response = self.client.post(
                f"/admin/events/{seat['event_id']}/seats",
                data={
                    "csrf_token": token,
                    "seat_id": seat["id"],
                    "buyer_name": "Алишер",
                    "buyer_phone": "+992 90 123 45 67",
                    "buyer_email": "alisher@example.com",
                },
                headers={"Accept": "application/json"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json["email_sent"])
        db = connect_db(str(self.database_path))
        try:
            booking = db.execute(
                "SELECT buyer_email FROM bookings WHERE ticket_code = ?",
                (response.json["ticket_code"],),
            ).fetchone()
            self.assertEqual(booking["buyer_email"], "alisher@example.com")
        finally:
            db.close()

    def test_discount_changes_future_free_seat_prices_and_shows_on_home_cards(self):
        token = self.login()
        db = connect_db(str(self.database_path))
        try:
            event = db.execute("SELECT id FROM events ORDER BY id LIMIT 1").fetchone()
            event_id = event["id"]
            original_seats = fetch_seats(db, event_id)
            first_free_seat = next(seat for seat in original_seats if not seat["is_booked"])
            second_free_seat = next(
                seat for seat in original_seats
                if not seat["is_booked"] and seat["id"] != first_free_seat["id"]
            )
            original_price = first_free_seat["price"]
        finally:
            db.close()

        discount_url = f"/admin/events/{event_id}/discount"
        invalid_response = self.client.post(
            discount_url,
            data={"csrf_token": token, "discount_percent": "101"},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(invalid_response.status_code, 400)

        discount_response = self.client.post(
            discount_url,
            data={"csrf_token": token, "discount_percent": "20"},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(discount_response.status_code, 200)
        self.assertEqual(discount_response.json["discount_percent"], 20)
        self.assertGreater(discount_response.json["available_seats"], 0)

        db = connect_db(str(self.database_path))
        try:
            discounted_seats = fetch_seats(db, event_id)
            discounted_seat = next(
                seat for seat in discounted_seats if seat["id"] == first_free_seat["id"]
            )
            expected_price = (original_price * 80 + 50) // 100
            self.assertEqual(discounted_seat["price"], expected_price)
            self.assertEqual(discounted_seat["discount_percent"], 20)
        finally:
            db.close()

        home_page = self.client.get("/")
        self.assertIn("−20%", home_page.get_data(as_text=True))

        with patch("admin.send_ticket_email"):
            assignment = self.client.post(
                f"/admin/events/{event_id}/seats",
                data={
                    "csrf_token": token,
                    "seat_id": second_free_seat["id"],
                    "buyer_name": "Алишер",
                    "buyer_phone": "+992 90 123 45 67",
                    "buyer_email": "alisher@example.com",
                },
                headers={"Accept": "application/json"},
            )
        self.assertEqual(assignment.status_code, 200)
        self.assertEqual(assignment.json["price"], (second_free_seat["price"] * 80 + 50) // 100)

        db = connect_db(str(self.database_path))
        try:
            third_free_seat = next(
                seat for seat in fetch_seats(db, event_id)
                if not seat["is_booked"]
                and seat["id"] not in (first_free_seat["id"], second_free_seat["id"])
            )
            reservation = reserve_seats(
                db,
                event_id,
                [third_free_seat["id"]],
                "Фаррух",
                "+992 90 123 45 67",
                "buyer@example.com",
            )
            reserved_price = reservation["total"]
        finally:
            db.close()

        changed_discount = self.client.post(
            discount_url,
            data={"csrf_token": token, "discount_percent": "50"},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(changed_discount.status_code, 200)

        db = connect_db(str(self.database_path))
        try:
            fetched_reservation = fetch_reservation(db, reservation["reservation_uuid"])
            self.assertEqual(fetched_reservation["total"], reserved_price)
            completed = complete_reservation(db, reservation["reservation_uuid"])
            self.assertEqual(completed["tickets"][0]["price"], reserved_price)
            existing_booking = db.execute(
                "SELECT price FROM bookings WHERE ticket_code = ?",
                (assignment.json["ticket_code"],),
            ).fetchone()
            self.assertEqual(existing_booking["price"], assignment.json["price"])
        finally:
            db.close()

    def test_ticket_cannot_be_checked_in_from_another_event_card(self):
        token = self.login()
        db = connect_db(str(self.database_path))
        try:
            first_seat = db.execute(
                "SELECT id, event_id FROM seats WHERE is_booked = 0 "
                "ORDER BY event_id, id LIMIT 1"
            ).fetchone()
            other_seat = db.execute(
                "SELECT id, event_id FROM seats "
                "WHERE is_booked = 0 AND event_id != ? ORDER BY event_id, id LIMIT 1",
                (first_seat["event_id"],),
            ).fetchone()
            ticket_code = book_seat(
                db, first_seat["event_id"], first_seat["id"],
                "Алишер", "+992 90 123 45 67",
            )
            other_event_id = other_seat["event_id"]
        finally:
            db.close()

        response = self.client.post(
            f"/admin/events/{other_event_id}/tickets/check",
            data={"csrf_token": token, "ticket_code": ticket_code},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["status"], "wrong_event")
        self.assertTrue(response.json["ticket"]["event_title"])

    def test_ticket_check_in_requires_admin_and_csrf(self):
        response = self.client.post(
            "/admin/events/1/tickets/check",
            data={"ticket_code": "SHN-ABC123"},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response.json["error"],
            "Сеанс админ-панели завершён. Войдите снова.",
        )

        token = self.login()
        response = self.client.post(
            "/admin/events/1/tickets/check",
            data={"ticket_code": "SHN-ABC123"},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json["error"], "Сеанс устарел. Обновите страницу и попробуйте снова.")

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
        catalog_html = response.get_data(as_text=True)
        self.assertIn("Каталог мероприятий", catalog_html)
        self.assertIn(DEFAULT_VENUE, catalog_html)
        self.assertIn('id="filter-toggle"', catalog_html)
        self.assertIn('id="filter-category"', catalog_html)
        self.assertIn('id="filter-venue"', catalog_html)
        self.assertIn('<option value="Концерт">Концерт</option>', catalog_html)
        self.assertIn(
            f'<option value="{DEFAULT_VENUE}">{DEFAULT_VENUE}</option>',
            catalog_html,
        )
        self.assertIn("poster--curtain", catalog_html)
        self.assertNotIn("images/concert.jpg", catalog_html)

        response = self.client.get("/event/1")
        self.assertEqual(response.status_code, 200)
        event_html = response.get_data(as_text=True)
        self.assertNotIn("Мышь — осмотр", event_html)
        self.assertNotRegex(
            event_html,
            r">\s*(?:Задние|Средние|Элитные), ряды",
        )
        self.assertNotIn("Тарифы мест", event_html)
        self.assertLess(
            event_html.index('class="price-legend price-legend--hud"'),
            event_html.index('<aside class="panel"'),
        )
        self.assertEqual(event_html.count('class="price-legend__swatch '), 3)
        self.assertNotIn('class="legend"', event_html)
        event_json = re.search(
            r'<script type="application/json" id="event-data">(.*?)</script>',
            event_html,
            re.DOTALL,
        )
        self.assertIsNotNone(event_json)
        self.assertTrue(json.loads(event_json.group(1))["priceZonesColored"])

    def test_only_first_four_rows_use_elite_tariff_at_both_venues(self):
        for venue, layout in VENUE_LAYOUTS.items():
            with self.subTest(venue=venue):
                self.assertEqual(layout["front_row_end"], 4)
                self.assertEqual(
                    [seat_price_tier_for_row(venue, row) for row in range(1, 6)],
                    ["front", "front", "front", "front", "middle"],
                )
                self.assertEqual(
                    seat_price_tier_for_row(
                        venue,
                        layout["middle_row_end"] + 1,
                    ),
                    "back",
                )

        self.login()
        dashboard_html = self.client.get("/admin/").get_data(as_text=True)
        self.assertIn("Элитный тариф", dashboard_html)
        self.assertIn("1–4", dashboard_html)

    def test_default_event_page_uses_the_reference_seating_plan(self):
        response = self.client.get("/event/1")
        self.assertEqual(response.status_code, 200)
        event_html = response.get_data(as_text=True)
        event_data = re.search(
            r'<script type="application/json" id="event-data">(.*?)</script>',
            event_html,
            re.DOTALL,
        )
        seats_data = re.search(
            r'<script type="application/json" id="seats-data">(.*?)</script>',
            event_html,
            re.DOTALL,
        )
        self.assertIsNotNone(event_data)
        self.assertIsNotNone(seats_data)
        self.assertEqual(json.loads(event_data.group(1))["splitRows"], 7)
        expected_counts = (32,) * 7 + (35,) * 11
        seats = json.loads(seats_data.group(1))
        row_counts = {}
        for seat in seats:
            row_counts[seat["row_num"]] = row_counts.get(seat["row_num"], 0) + 1
        self.assertEqual(tuple(row_counts[row] for row in sorted(row_counts)), expected_counts)

    def test_ensure_halls_removes_unused_legacy_seats_but_keeps_bookings(self):
        db = connect_db(str(self.database_path))
        try:
            event_id = db.execute(
                "SELECT id FROM events WHERE venue = ? ORDER BY id LIMIT 1",
                (DEFAULT_VENUE,),
            ).fetchone()["id"]
            booked_seat = db.execute(
                "SELECT id FROM seats WHERE event_id = ? AND row_num = 18 "
                "AND seat_num = 35",
                (event_id,),
            ).fetchone()
            db.execute(
                "UPDATE seats SET is_booked = 1 WHERE id = ?",
                (booked_seat["id"],),
            )
            db.execute(
                "INSERT INTO bookings "
                "(ticket_code, event_id, seat_id, buyer_name, buyer_phone, price) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    "SHN-PLAN01",
                    event_id,
                    booked_seat["id"],
                    "Test Buyer",
                    "+992 90 000 00 00",
                    150,
                ),
            )
            db.execute(
                "INSERT INTO seats (event_id, row_num, seat_num, is_booked) "
                "VALUES (?, 19, 1, 0)",
                (event_id,),
            )

            ensure_halls(db)

            seat_counts = db.execute(
                "SELECT row_num, COUNT(*) AS seat_count FROM seats "
                "WHERE event_id = ? GROUP BY row_num ORDER BY row_num",
                (event_id,),
            ).fetchall()
            self.assertEqual(
                tuple(row["seat_count"] for row in seat_counts),
                VENUE_LAYOUTS[DEFAULT_VENUE]["row_seat_counts"],
            )
            self.assertIsNotNone(
                db.execute(
                    "SELECT 1 FROM bookings WHERE seat_id = ?",
                    (booked_seat["id"],),
                ).fetchone()
            )
        finally:
            db.close()

    def test_imported_event_can_be_edited_without_a_duration(self):
        token = self.login()
        db = connect_db(str(self.database_path))
        try:
            event = dict(
                db.execute(
                    "SELECT id, title, category, venue, event_date, price, "
                    "price_middle, price_front, age_limit "
                    "FROM events WHERE poster_image = ?",
                    ("uploads/posters/ticketon_cat_in_the_hat.jpg",),
                ).fetchone()
            )
        finally:
            db.close()

        edit_page = self.client.get(f"/admin/?edit_id={event['id']}")
        self.assertEqual(edit_page.status_code, 200)
        self.assertIn("The Cat in the Hat", edit_page.get_data(as_text=True))

        event.update(
            {
                "csrf_token": token,
                "title": "The Cat in the Hat — updated",
                "event_date": event["event_date"].replace(" ", "T"),
                "age_limit": str(event["age_limit"]),
                "price": str(event["price"]),
                "price_middle": str(event["price_middle"]),
                "price_front": str(event["price_front"]),
            }
        )
        response = self.client.post(
            f"/admin/events/{event['id']}/edit",
            data=event,
        )
        self.assertEqual(response.status_code, 303)

        db = connect_db(str(self.database_path))
        try:
            updated = db.execute(
                "SELECT title, duration_minutes FROM events WHERE id = ?",
                (event["id"],),
            ).fetchone()
            self.assertEqual(updated["title"], "The Cat in the Hat — updated")
            self.assertIsNone(updated["duration_minutes"])
        finally:
            db.close()

    def test_promo_image_upload_is_used_and_removed_with_event(self):
        token = self.login()
        event_data = {
            "csrf_token": token,
            "title": "Событие с промо-фото",
            "category": "Шоу",
            "venue": DEFAULT_VENUE,
            "event_date": "2027-03-15T19:00",
            "price": "100",
            "price_middle": "200",
            "price_front": "300",
            "duration_minutes": "90",
            "age_limit": "6",
            "poster_image": (
                BytesIO(base64.b64decode(
                    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/lJkAAAAASUVORK5CYII="
                )),
                "promo.png",
            ),
        }
        response = self.client.post("/admin/events", data=event_data)
        self.assertEqual(response.status_code, 303)

        db = connect_db(str(self.database_path))
        try:
            event = db.execute(
                "SELECT id, poster_image FROM events WHERE title = ?",
                ("Событие с промо-фото",),
            ).fetchone()
            event_id = event["id"]
            poster_image = event["poster_image"]
            self.assertTrue(poster_image.startswith("uploads/posters/"))
        finally:
            db.close()

        poster_path = Path(self.app.config["POSTER_UPLOAD_FOLDER"]) / Path(poster_image).name
        self.assertTrue(poster_path.is_file())
        catalog_html = self.client.get("/").get_data(as_text=True)
        self.assertIn(f'/static/{poster_image}', catalog_html)
        dashboard_html = self.client.get("/admin/").get_data(as_text=True)
        self.assertIn(f'/static/{poster_image}', dashboard_html)
        self.assertIn("event-row__cover", dashboard_html)
        event_html = self.client.get(f"/event/{event_id}").get_data(as_text=True)
        self.assertNotIn(f'/static/{poster_image}', event_html)

        edit_data = dict(event_data, poster_image="")
        response = self.client.post(
            f"/admin/events/{event_id}/edit",
            data=edit_data,
        )
        self.assertEqual(response.status_code, 303)
        db = connect_db(str(self.database_path))
        try:
            saved_poster = db.execute(
                "SELECT poster_image FROM events WHERE id = ?",
                (event_id,),
            ).fetchone()["poster_image"]
            self.assertEqual(saved_poster, poster_image)
        finally:
            db.close()

        response = self.client.post(
            f"/admin/events/{event_id}/delete",
            data={"csrf_token": token},
        )
        self.assertEqual(response.status_code, 303)
        self.assertFalse(poster_path.exists())

    def test_promo_upload_rejects_non_image_files(self):
        token = self.login()
        response = self.client.post(
            "/admin/events",
            data={
                "csrf_token": token,
                "title": "Событие без SVG",
                "category": "Шоу",
                "venue": DEFAULT_VENUE,
                "event_date": "2027-03-16T19:00",
                "price": "100",
                "price_middle": "200",
                "price_front": "300",
                "duration_minutes": "90",
                "age_limit": "6",
                "poster_image": (BytesIO(b"<svg></svg>"), "promo.svg"),
            },
        )
        self.assertEqual(response.status_code, 302)
        dashboard_html = self.client.get("/admin/").get_data(as_text=True)
        self.assertIn("Загрузите изображение PNG, JPEG, GIF или WebP", dashboard_html)
        db = connect_db(str(self.database_path))
        try:
            self.assertIsNone(
                db.execute(
                    "SELECT id FROM events WHERE title = ?",
                    ("Событие без SVG",),
                ).fetchone()
            )
        finally:
            db.close()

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
                sum(VENUE_LAYOUTS[DEFAULT_VENUE]["row_seat_counts"]),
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
            "buyer_email": "alisher@example.com",
        }
        with patch("admin.send_ticket_email"):
            response = self.client.post(
                f"/admin/events/{event_id}/seats",
                data=assign_data,
            )
        self.assertEqual(response.status_code, 303)
        dashboard_html = self.client.get("/admin/").get_data(as_text=True)
        self.assertIn('class="seat-cell seat-cell--booked"', dashboard_html)
        self.assertIn('data-buyer-name="Алишер"', dashboard_html)
        self.assertIn(
            f'data-release-url="/admin/events/{event_id}/seats/{seat_id}/release"',
            dashboard_html,
        )
        self.assertIn("data-seat-selection", dashboard_html)
        self.assertNotIn("data-seat-assign-toggle", dashboard_html)
        self.assertIn('data-seat-assign-form', dashboard_html)
        self.assertIn("data-seat-discount-toggle", dashboard_html)
        self.assertIn('class="seat-discount" data-seat-discount-form', dashboard_html)
        self.assertIn('id="seat-discount-', dashboard_html)
        self.assertIn("Освободить место после возврата", dashboard_html)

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
        dashboard_html = self.client.get("/admin/").get_data(as_text=True)
        self.assertIn('data-buyer-name="Фаррух"', dashboard_html)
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

        with patch("admin.send_ticket_email"):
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

    def test_new_venue_creates_22_row_split_layout_and_keeps_venue(self):
        token = self.login()
        event_data = {
            "csrf_token": token,
            "title": "Событие в Кохи Суруш",
            "category": "Шоу",
            "venue": KOHISURUSH_VENUE,
            "event_date": "2027-02-15T19:00",
            "price": "200",
            "price_middle": "300",
            "price_front": "400",
            "duration_minutes": "100",
            "age_limit": "12",
        }
        response = self.client.post(
            "/admin/events",
            data=event_data,
        )
        self.assertEqual(response.status_code, 303)

        db = connect_db(str(self.database_path))
        try:
            event = db.execute(
                "SELECT id, venue FROM events WHERE title = ?",
                ("Событие в Кохи Суруш",),
            ).fetchone()
            self.assertEqual(event["venue"], KOHISURUSH_VENUE)
            event_id = event["id"]
            rows = db.execute(
                "SELECT row_num, COUNT(*) AS seat_count FROM seats "
                "WHERE event_id = ? GROUP BY row_num ORDER BY row_num",
                (event_id,),
            ).fetchall()
            expected_counts = VENUE_LAYOUTS[KOHISURUSH_VENUE]["row_seat_counts"]
            self.assertEqual(len(rows), 22)
            self.assertEqual(
                tuple(row["seat_count"] for row in rows),
                expected_counts,
            )
            seat_prices = fetch_seats(db, event_id)
            for row_num, expected_price in (
                (1, 400),
                (4, 400),
                (5, 300),
                (12, 300),
                (16, 300),
                (17, 200),
                (22, 200),
            ):
                self.assertEqual(
                    next(seat["price"] for seat in seat_prices if seat["row_num"] == row_num),
                    expected_price,
                )
        finally:
            db.close()

        catalog_html = self.client.get("/").get_data(as_text=True)
        self.assertIn(KOHISURUSH_VENUE, catalog_html)

        admin_html = self.client.get("/admin/").get_data(as_text=True)
        self.assertIn(
            "seat-cell--price-colored seat-cell--price-front",
            admin_html,
        )
        self.assertIn("seat-cell--price-back", admin_html)

        event_page = self.client.get(f"/event/{event_id}")
        self.assertEqual(event_page.status_code, 200)
        event_html = event_page.get_data(as_text=True)
        event_json = re.search(
            r'<script type="application/json" id="event-data">(.*?)</script>',
            event_html,
            re.DOTALL,
        )
        seats_json = re.search(
            r'<script type="application/json" id="seats-data">(.*?)</script>',
            event_html,
            re.DOTALL,
        )
        self.assertIsNotNone(event_json)
        self.assertIsNotNone(seats_json)
        self.assertEqual(json.loads(event_json.group(1))["roomWidth"], 40)
        self.assertEqual(json.loads(event_json.group(1))["stageWidth"], 36)
        self.assertTrue(json.loads(event_json.group(1))["priceZonesColored"])
        rendered_seats = json.loads(seats_json.group(1))
        front_seat = next(
            seat for seat in rendered_seats
            if seat["row_num"] == 1 and seat["seat_num"] == 1
        )
        self.assertEqual(front_seat["price"], 400)
        self.assertEqual(front_seat["price_tier"], "front")
        self.assertNotIn('class="legend"', event_html)
        self.assertIn('id="ticket-price"', event_html)

        db = connect_db(str(self.database_path))
        try:
            seat_id = db.execute(
                "SELECT id FROM seats WHERE event_id = ? AND row_num = 1 "
                "AND seat_num = 1",
                (event_id,),
            ).fetchone()["id"]
        finally:
            db.close()
        response = self.client.post(
            f"/admin/events/{event_id}/seats",
            data={
                "csrf_token": token,
                "seat_id": str(seat_id),
                "buyer_name": "Покупатель",
                "buyer_phone": "+992 90 123 45 67",
                "buyer_email": "buyer@example.com",
            },
        )
        self.assertEqual(response.status_code, 303)
        change_venue = dict(event_data, venue=DEFAULT_VENUE)
        response = self.client.post(
            f"/admin/events/{event_id}/edit",
            data=change_venue,
        )
        self.assertEqual(response.status_code, 302)

        init_db(str(self.database_path))
        db = connect_db(str(self.database_path))
        try:
            event = db.execute(
                "SELECT venue FROM events WHERE title = ?",
                ("Событие в Кохи Суруш",),
            ).fetchone()
            self.assertEqual(event["venue"], KOHISURUSH_VENUE)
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
