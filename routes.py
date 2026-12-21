import json
import os
import re
import smtplib
import io
import uuid
from email.message import EmailMessage
from email.mime.image import MIMEImage
from pathlib import Path

from flask import Blueprint, abort, make_response, redirect, render_template, request, url_for, jsonify, send_file

import qrcode

from config import VENUE_LAYOUTS
from database import (
    SeatUnavailable,
    ReservationUnavailable,
    book_seat,
    complete_reservation,
    discounted_seat_price,
    fetch_event,
    fetch_seats,
    fetch_reservation,
    get_db,
    reserve_seats,
)
from validation import normalize_email, normalize_name, normalize_phone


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
        display_event["discounted_price"] = discounted_seat_price(
            event["price"],
            event["discount_percent"],
        )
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
    discounted_prices = {
        "back": discounted_seat_price(event["price"], event["discount_percent"]),
        "middle": discounted_seat_price(
            event["price_middle"],
            event["discount_percent"],
        ),
        "front": discounted_seat_price(
            event["price_front"],
            event["discount_percent"],
        ),
    }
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
        discounted_prices=discounted_prices,
        price_ranges={
            "back": f"{venue_layout['middle_row_end'] + 1}–{len(venue_layout['row_seat_counts'])}",
            "middle": f"{venue_layout['front_row_end'] + 1}–{venue_layout['middle_row_end']}",
            "front": f"1–{venue_layout['front_row_end']}",
        },
    )
    response = make_response(page, status)
    response.headers["Cache-Control"] = "no-store"
    return response


def send_ticket_email(recipient, event, order):
    smtp_host = os.environ.get("SMTP_HOST")
    smtp_port = os.environ.get("SMTP_PORT")
    smtp_user = os.environ.get("SMTP_USER")
    smtp_password = os.environ.get("SMTP_PASSWORD")
    mail_from = os.environ.get("MAIL_FROM")
    if not all((smtp_host, smtp_port, smtp_user, smtp_password, mail_from)):
        raise RuntimeError("SMTP settings are not configured in .env")

    message = EmailMessage()
    message["Subject"] = f"Чек и билеты: {event['title']}"
    message["From"] = mail_from
    message["To"] = recipient

    ticket_html = []
    for index, ticket in enumerate(order["tickets"], start=1):
        cid = f"qr-{index}"
        ticket_html.append(
            f"""
            <tr>
              <td style="padding:12px;border:1px solid #ddd;">
                <strong>Билет {index}: Ряд {ticket['row_num']} · Место {ticket['seat_num']}</strong><br>
                Код: {ticket['ticket_code']}<br>
                Цена: {ticket['price']} сомони
              </td>
              <td style="padding:12px;border:1px solid #ddd;text-align:center;">
                <img src="cid:{cid}" alt="QR-код билета" width="180" height="180">
              </td>
            </tr>
            """
        )

    message.set_content(
        f"{event['title']}\nДата: {event['event_date']}\n"
        f"Общая сумма: {order['total']} сомони"
    )
    message.add_alternative(
        f"""
        <html><body style="font-family:Arial,sans-serif;color:#1f2937">
          <h2>{event['title']}</h2>
          <p><strong>Дата:</strong> {event['event_date']}</p>
          <p><strong>Покупатель:</strong> {order['buyer_name']}</p>
          <p><strong>Итого:</strong> {order['total']} сомони</p>
          <table style="border-collapse:collapse;width:100%">{''.join(ticket_html)}</table>
        </body></html>
        """,
        subtype="html",
    )

    for index, ticket in enumerate(order["tickets"], start=1):
        qr = qrcode.QRCode(version=None, box_size=10, border=4)
        qr.add_data(
            url_for("main.ticket_page", ticket_code=ticket["ticket_uuid"], _external=True)
        )
        qr.make(fit=True)
        image = qr.make_image(fill_color="black", back_color="white")
        qr_buffer = io.BytesIO()
        image.save(qr_buffer, format="PNG")
        cid = f"qr-{index}"
        qr_attachment = MIMEImage(qr_buffer.getvalue(), _subtype="png")
        qr_attachment.add_header("Content-ID", f"<{cid}>")
        qr_attachment.add_header(
            "Content-Disposition",
            "inline",
            filename=f"{ticket['ticket_uuid']}.png",
        )
        message.attach(qr_attachment)

    with smtplib.SMTP(smtp_host, int(smtp_port), timeout=20) as smtp:
        smtp.ehlo()
        smtp.starttls()
        smtp.login(smtp_user, smtp_password)
        smtp.send_message(message)


@main.route("/event/<int:event_id>/reserve", methods=["POST"])
def reserve_event_seats(event_id):
    data = request.get_json(silent=True) or {}
    name = normalize_name(str(data.get("name", "")))
    phone = normalize_phone(str(data.get("phone", "")))
    email = normalize_email(str(data.get("email", "")))
    seat_ids = data.get("seat_ids", [])

    if not isinstance(seat_ids, list):
        return jsonify(error="Некорректный список мест."), 400
    if name is None:
        return jsonify(error="Укажите корректное имя."), 400
    if phone is None:
        return jsonify(error="Укажите номер телефона в формате +992 XX XXX XX XX."), 400
    if email is None:
        return jsonify(error="Укажите корректный Email."), 400

    try:
        normalized_ids = [int(seat_id) for seat_id in seat_ids]
        reservation = reserve_seats(get_db(), event_id, normalized_ids, name, phone, email)
    except (SeatUnavailable, ValueError, TypeError):
        return jsonify(error="Одно или несколько мест уже заняты. Обновите выбор."), 409

    event = fetch_event(get_db(), event_id)
    return jsonify(
        reservation_uuid=reservation["reservation_uuid"],
        total=reservation["total"],
        seats=reservation["seats"],
        event_title=event["title"],
        buyer_email=email,
        expires_at=reservation["expires_at"],
    )


@main.route("/event/<int:event_id>/pay", methods=["POST"])
def pay_event_seats(event_id):
    data = request.get_json(silent=True) or {}
    reservation_uuid = str(data.get("reservation_uuid", "")).strip()
    if not reservation_uuid:
        return jsonify(error="Время бронирования истекло."), 400

    db = get_db()
    reservation = fetch_reservation(db, reservation_uuid)
    if reservation is None or reservation["event_id"] != event_id:
        return jsonify(error="Временная бронь истекла или не относится к этому мероприятию."), 409

    try:
        order = complete_reservation(db, reservation_uuid)
    except ReservationUnavailable:
        return jsonify(error="Временная бронь истекла. Выберите места заново."), 409
    except SeatUnavailable:
        return jsonify(error="Одно или несколько мест успели занять."), 409

    event = fetch_event(db, event_id)
    email_error = None
    try:
        send_ticket_email(order["buyer_email"], dict(event), order)
    except Exception as exc:
        email_error = str(exc)
        print(f"SMTP ticket delivery failed: {exc}", flush=True)

    return jsonify(
        order_uuid=order["order_uuid"],
        event_title=event["title"],
        event_date=event["event_date"],
        buyer_name=order["buyer_name"],
        total=order["total"],
        tickets=[
            {
                **ticket,
                "qr_url": url_for("main.ticket_qr", ticket_uuid=ticket["ticket_uuid"]),
            }
            for ticket in order["tickets"]
        ],
        email_error=email_error,
    )


@main.route("/qr/<ticket_uuid>")
def ticket_qr(ticket_uuid):
    try:
        uuid.UUID(ticket_uuid)
    except ValueError:
        abort(404)

    qr = qrcode.QRCode(version=None, box_size=10, border=4)
    qr.add_data(url_for("main.ticket_page", ticket_code=ticket_uuid, _external=True))
    qr.make(fit=True)
    image = qr.make_image(fill_color="black", back_color="white")
    output = io.BytesIO()
    image.save(output, format="PNG")
    output.seek(0)
    response = make_response(send_file(output, mimetype="image/png", download_name=f"{ticket_uuid}.png"))
    response.headers["Cache-Control"] = "no-store"
    return response


@main.route("/events/<int:event_id>")
def event_detail_page(event_id):
    event = dict(fetch_event(get_db(), event_id))
    event["discounted_price"] = discounted_seat_price(
        event["price"],
        event["discount_percent"],
    )
    return render_template("event_detail.html", event=event)


@main.route("/ticket/<ticket_code>")
def ticket_page(ticket_code):
    ticket = get_db().execute(
        """
        SELECT b.ticket_code, b.buyer_name,
               b.buyer_email, b.ticket_uuid,
               e.title, e.category, e.venue, e.event_date,
               e.duration_minutes, e.age_limit, b.price AS price,
               s.row_num, s.seat_num
        FROM bookings AS b
        JOIN events AS e ON e.id = b.event_id
        JOIN seats  AS s ON s.id = b.seat_id
        WHERE b.ticket_code = ? OR b.ticket_uuid = ?
        """,
        (ticket_code.upper(), ticket_code),
    ).fetchone()
    if ticket is None:
        abort(404)
    response = make_response(render_template("ticket.html", ticket=ticket))
    response.headers["Cache-Control"] = "no-store"
    return response
