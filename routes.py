import json
import re
from pathlib import Path

from flask import Blueprint, abort, make_response, redirect, render_template, request, url_for

from config import VENUE_LAYOUTS
from database import (
    SeatUnavailable,
    book_seat,
    fetch_event,
    fetch_seats,
    get_db,
)
from validation import normalize_name, normalize_phone


main = Blueprint("main", __name__)


@main.route("/")
def index():
    events = get_db().execute(
        """
        SELECT e.*, COALESCE(SUM(s.is_booked = 0), 0) AS free_seats
        FROM events AS e
        LEFT JOIN seats AS s ON s.event_id = e.id
        GROUP BY e.id
        ORDER BY e.event_date, e.id
        """
    ).fetchall()
    catalog_path = Path(__file__).with_name("ticketon_events.json")
    with catalog_path.open(encoding="utf-8") as file:
        catalog_events = json.load(file)

    ticketon_posters = {
        event["poster_image"] for event in catalog_events
    }
    display_events = []
    for event in events:
        display_event = dict(event)
        display_event["is_ticketon"] = event["poster_image"] in ticketon_posters
        display_events.append(display_event)
    display_events.sort(key=lambda event: event["event_date"])
    popular_categories = {"Концерт", "Шоу", "Досуг и развлечения"}
    popular_events = [
        event for event in display_events
        if event["category"] in popular_categories
    ][:8]
    movie_events = [
        event for event in display_events if event["category"] == "Кино"
    ]
    concert_events = [
        event for event in display_events if event["category"] == "Концерт"
    ]

    return render_template(
        "index.html",
        events=events,
        display_events=display_events,
        popular_events=popular_events,
        movie_events=movie_events,
        concert_events=concert_events,
        event_count=len(display_events),
        categories=sorted({event["category"] for event in display_events}),
        venues=sorted({event["venue"] for event in display_events}),
    )


@main.route("/event/<int:event_id>", methods=["GET", "POST"])
def event_page(event_id):
    db = get_db()
    event = fetch_event(db, event_id)
    form = {"name": "", "phone": "+992 ", "seat_id": None}
    error = None
    status = 200

    if request.method == "POST":
        form["name"] = request.form.get("buyer_name", "")
        form["phone"] = request.form.get("buyer_phone", "")
        seat_raw = request.form.get("seat_id", "")
        if re.fullmatch(r"[0-9]{1,9}", seat_raw):
            form["seat_id"] = int(seat_raw)

        name = normalize_name(form["name"])
        phone = normalize_phone(form["phone"])

        if form["seat_id"] is None:
            error, status = "Выберите свободное место в зале.", 400
        elif name is None:
            error, status = "Укажите имя: от 2 до 60 букв.", 400
        elif phone is None:
            error, status = "Укажите номер в формате +992 XX XXX XX XX.", 400
        else:
            try:
                code = book_seat(db, event_id, form["seat_id"], name, phone)
            except SeatUnavailable:
                error, status = "Это место уже занято. Выберите другое.", 409
                form["seat_id"] = None
            else:
                return redirect(url_for("main.ticket_page", ticket_code=code), code=303)

    venue_layout = VENUE_LAYOUTS[event["venue"]]
    page = render_template(
        "event.html",
        event=event,
        seats=fetch_seats(db, event_id),
        form=form,
        error=error,
        color_seats_by_price=True,
        room_width=venue_layout["room_width"],
        stage_width=venue_layout["stage_width"],
        split_rows=venue_layout["split_rows"],
        price_ranges={
            "back": f"{venue_layout['middle_row_end'] + 1}–{len(venue_layout['row_seat_counts'])}",
            "middle": f"{venue_layout['front_row_end'] + 1}–{venue_layout['middle_row_end']}",
            "front": f"1–{venue_layout['front_row_end']}",
        },
    )
    response = make_response(page, status)
    response.headers["Cache-Control"] = "no-store"
    return response


@main.route("/events/<int:event_id>")
def event_detail_page(event_id):
    event = fetch_event(get_db(), event_id)
    return render_template("event_detail.html", event=event)


@main.route("/ticket/<ticket_code>")
def ticket_page(ticket_code):
    ticket = get_db().execute(
        """
        SELECT b.ticket_code, b.buyer_name,
               e.title, e.category, e.venue, e.event_date,
               e.duration_minutes, e.age_limit, b.price AS price,
               s.row_num, s.seat_num
        FROM bookings AS b
        JOIN events AS e ON e.id = b.event_id
        JOIN seats  AS s ON s.id = b.seat_id
        WHERE b.ticket_code = ?
        """,
        (ticket_code.upper(),),
    ).fetchone()
    if ticket is None:
        abort(404)
    response = make_response(render_template("ticket.html", ticket=ticket))
    response.headers["Cache-Control"] = "no-store"
    return response
