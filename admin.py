import hmac
import os
import re
import secrets
import smtplib
from datetime import datetime
from functools import wraps
from urllib.parse import unquote, urlsplit

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from config import (
    AGE_LIMITS,
    EVENT_CATEGORIES,
    MAX_DURATION_MINUTES,
    MAX_SQLITE_INT,
    VENUE_LAYOUTS,
    VENUES,
)
from database import (
    SeatUnavailable,
    VenueChangeBlocked,
    book_seat,
    check_in_ticket,
    create_event,
    discounted_seat_price,
    delete_event as remove_event,
    fetch_event,
    get_db,
    release_seat,
    seat_price_for_row,
    seat_price_tier_for_row,
    set_event_discount,
    undo_ticket_check_in,
    update_booking_owner,
    update_event,
)
from routes import send_ticket_email
from validation import normalize_email, normalize_name, normalize_phone


admin = Blueprint("admin", __name__, url_prefix="/admin")
MAX_POSTER_BYTES = 5 * 1024 * 1024
POSTER_DIRECTORY = "uploads/posters/"


@admin.after_request
def prevent_admin_page_caching(response):
    response.headers["Cache-Control"] = "no-store"
    return response


def _ensure_admin_configured():
    secret_key = current_app.config.get("SECRET_KEY")
    username = current_app.config.get("ADMIN_USERNAME")
    password = current_app.config.get("ADMIN_PASSWORD")
    if not all(isinstance(value, str) and value for value in (secret_key, username, password)):
        abort(
            503,
            description=(
                "Админка не настроена. Задайте SECRET_KEY, ADMIN_USERNAME "
                "и ADMIN_PASSWORD в переменных окружения."
            ),
        )
    if len(secret_key) < 32 or len(password) < 4:
        abort(
            503,
            description=(
                "SECRET_KEY должен содержать не менее 32 символов, "
                "а ADMIN_PASSWORD — не менее 4."
            ),
        )


def _csrf_token():
    token = session.get("csrf_token")
    if not isinstance(token, str):
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def _check_csrf():
    expected = session.get("csrf_token")
    supplied = request.form.get("csrf_token")
    if not isinstance(expected, str) or not isinstance(supplied, str):
        abort(400, description="Недействительный CSRF-токен.")
    if not hmac.compare_digest(expected.encode("utf-8"), supplied.encode("utf-8")):
        abort(400, description="Недействительный CSRF-токен.")


def _csrf_is_valid():
    expected = session.get("csrf_token")
    supplied = request.form.get("csrf_token")
    return (
        isinstance(expected, str)
        and isinstance(supplied, str)
        and hmac.compare_digest(expected.encode("utf-8"), supplied.encode("utf-8"))
    )


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        _ensure_admin_configured()
        if session.get("admin_authenticated") is not True:
            if request.accept_mimetypes.best == "application/json":
                return jsonify(error="Сеанс админ-панели завершён. Войдите снова."), 401
            return redirect(url_for("admin.login"))
        return view(*args, **kwargs)

    return wrapped


def _parse_id(value, field_name):
    if not re.fullmatch(r"[0-9]{1,19}", value or ""):
        raise ValueError(f"Некорректный идентификатор {field_name}.")
    parsed = int(value)
    if parsed < 1 or parsed > MAX_SQLITE_INT:
        raise ValueError(f"Некорректный идентификатор {field_name}.")
    return parsed


def _event_values():
    title = request.form.get("title", "").strip()
    category = request.form.get("category", "")
    venue = request.form.get("venue", "")
    event_date = request.form.get("event_date", "")
    back_price_raw = request.form.get("price", "")
    middle_price_raw = request.form.get("price_middle", "")
    front_price_raw = request.form.get("price_front", "")
    duration_raw = request.form.get("duration_minutes", "")
    age_raw = request.form.get("age_limit", "")

    if not title or len(title) > 120:
        raise ValueError("Название должно содержать от 1 до 120 символов.")
    if category not in EVENT_CATEGORIES:
        raise ValueError("Выберите допустимую категорию.")
    if venue not in VENUES:
        raise ValueError("Выберите доступное место проведения.")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", event_date):
        raise ValueError("Укажите дату и время мероприятия.")
    try:
        normalized_date = datetime.strptime(event_date, "%Y-%m-%dT%H:%M")
    except ValueError as exc:
        raise ValueError("Укажите корректные дату и время.") from exc
    prices = []
    for raw_price in (back_price_raw, middle_price_raw, front_price_raw):
        if not re.fullmatch(r"[0-9]{1,19}", raw_price):
            raise ValueError("Все три цены должны быть целыми числами не меньше нуля.")
        price = int(raw_price)
        if price > MAX_SQLITE_INT:
            raise ValueError("Цена слишком велика.")
        prices.append(price)
    back_price, middle_price, front_price = prices
    if not back_price <= middle_price <= front_price:
        raise ValueError(
            "Цена задних рядов должна быть не выше средней, "
            "а средней — не выше передней."
        )
    if duration_raw:
        if not re.fullmatch(r"[0-9]{1,4}", duration_raw):
            raise ValueError("Укажите длительность в минутах.")
        duration_minutes = int(duration_raw)
        if not 1 <= duration_minutes <= MAX_DURATION_MINUTES:
            raise ValueError("Длительность должна быть от 1 до 1440 минут.")
    else:
        duration_minutes = None
    if not re.fullmatch(r"[0-9]{1,2}", age_raw):
        raise ValueError("Выберите возрастное ограничение.")
    age_limit = int(age_raw)
    if age_limit not in AGE_LIMITS:
        raise ValueError("Выберите допустимое возрастное ограничение.")

    return (
        title,
        category,
        venue,
        normalized_date.strftime("%Y-%m-%d %H:%M"),
        back_price,
        middle_price,
        front_price,
        duration_minutes,
        age_limit,
    )


def _dashboard_url(edit_id=None):
    values = {}
    if edit_id is not None:
        values["edit_id"] = edit_id
    return url_for("admin.dashboard", **values)


def _image_extension(contents):
    if contents.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if contents.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if contents.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if len(contents) >= 12 and contents[:4] == b"RIFF" and contents[8:12] == b"WEBP":
        return ".webp"
    return None


def _save_poster_image():
    upload = request.files.get("poster_image")
    if upload is None or not upload.filename:
        return None

    contents = upload.stream.read(MAX_POSTER_BYTES + 1)
    if len(contents) > MAX_POSTER_BYTES:
        raise ValueError("Размер промо-фото не должен превышать 5 МБ.")
    extension = _image_extension(contents)
    if extension is None:
        raise ValueError("Загрузите изображение PNG, JPEG, GIF или WebP.")

    filename = f"{secrets.token_hex(16)}{extension}"
    relative_path = f"{POSTER_DIRECTORY}{filename}"
    upload_directory = current_app.config["POSTER_UPLOAD_FOLDER"]
    os.makedirs(upload_directory, exist_ok=True)
    file_path = os.path.join(upload_directory, filename)
    created = False
    try:
        with open(file_path, "xb") as image_file:
            created = True
            image_file.write(contents)
    except OSError:
        if created and os.path.exists(file_path):
            os.remove(file_path)
        raise
    return relative_path


def _remove_poster_image(relative_path):
    if not relative_path or not relative_path.startswith(POSTER_DIRECTORY):
        return
    filename = relative_path[len(POSTER_DIRECTORY):]
    if filename in ("", ".", "..") or os.path.basename(filename) != filename:
        return
    file_path = os.path.join(current_app.config["POSTER_UPLOAD_FOLDER"], filename)
    try:
        os.remove(file_path)
    except FileNotFoundError:
        pass


@admin.route("/login", methods=["GET", "POST"])
def login():
    _ensure_admin_configured()
    token = _csrf_token()

    if session.get("admin_authenticated") is True:
        return redirect(url_for("admin.dashboard"))

    if request.method == "POST":
        _check_csrf()
        username = request.form.get("username", "").encode("utf-8")
        password = request.form.get("password", "").encode("utf-8")
        expected_username = current_app.config["ADMIN_USERNAME"].encode("utf-8")
        expected_password = current_app.config["ADMIN_PASSWORD"].encode("utf-8")
        username_matches = hmac.compare_digest(username, expected_username)
        password_matches = hmac.compare_digest(password, expected_password)
        if username_matches and password_matches:
            session.clear()
            session["admin_authenticated"] = True
            token = _csrf_token()
            return redirect(url_for("admin.dashboard"), code=303)
        return (
            render_template("admin_login.html", csrf_token=token,
                            error="Неверный логин или пароль."),
            401,
        )

    return render_template("admin_login.html", csrf_token=token, error=None)


@admin.route("/logout", methods=["POST"])
@admin_required
def logout():
    _check_csrf()
    session.clear()
    return redirect(url_for("admin.login"), code=303)


@admin.route("/events/<int:event_id>/tickets/check", methods=["POST"])
@admin_required
def check_ticket_route(event_id):
    if not _csrf_is_valid():
        return jsonify(error="Сеанс устарел. Обновите страницу и попробуйте снова."), 400
    fetch_event(get_db(), event_id)
    ticket_identifier = request.form.get("ticket_code", "").strip()
    if not ticket_identifier or len(ticket_identifier) > 256:
        return jsonify(error="Введите корректный код билета."), 400
    try:
        ticket_path = urlsplit(ticket_identifier).path
    except ValueError:
        ticket_path = ticket_identifier
    path_match = re.search(r"(?:^|/)(?:ticket|qr)/([^/]+)/?$", ticket_path)
    if path_match:
        ticket_identifier = unquote(path_match.group(1))

    result = check_in_ticket(get_db(), event_id, ticket_identifier)
    messages = {
        "valid": "Билет действителен. Вход отмечен.",
        "used": "Этот билет уже использован. Повторный вход запрещён.",
        "not_found": "Такого билета нет в базе.",
        "wrong_event": "Билет найден, но относится к другому мероприятию:",
    }
    response = {"status": result["status"], "message": messages[result["status"]]}
    if "ticket" in result:
        response["ticket"] = result["ticket"]
    if request.accept_mimetypes.best != "application/json":
        message = response["message"]
        if "ticket" in response:
            ticket = response["ticket"]
            message += (
                f" {ticket['event_title']} — ряд {ticket['row_num']}, "
                f"место {ticket['seat_num']}."
            )
        flash(message, "success" if result["status"] == "valid" else "error")
        return redirect(_dashboard_url(), code=303)
    return jsonify(response)


@admin.route("/events/<int:event_id>/tickets/check/undo", methods=["POST"])
@admin_required
def undo_ticket_check_in_route(event_id):
    if not _csrf_is_valid():
        return jsonify(error="Сеанс устарел. Обновите страницу и попробуйте снова."), 400
    fetch_event(get_db(), event_id)
    ticket_code = request.form.get("ticket_code", "").strip()
    if not ticket_code or len(ticket_code) > 256:
        return jsonify(error="Некорректный код билета."), 400
    if not undo_ticket_check_in(get_db(), event_id, ticket_code):
        return jsonify(error="Билет не найден среди проверенных для этого мероприятия."), 404
    return jsonify(message="Отметка о входе отменена. Билет снова можно проверить.")


@admin.route("/")
@admin_required
def dashboard():
    db = get_db()
    events = db.execute(
        """
        SELECT e.*,
               COUNT(s.id) - COALESCE(SUM(s.is_booked), 0) AS free_seats,
               COALESCE(SUM(s.is_booked), 0) AS booked_seats
        FROM events AS e
        LEFT JOIN seats AS s ON s.event_id = e.id
        GROUP BY e.id
        ORDER BY e.event_date, e.id
        """
    ).fetchall()

    seat_maps = {}
    for event in events:
        layout = VENUE_LAYOUTS[event["venue"]]
        row_seat_counts = layout["row_seat_counts"]
        split_rows = layout.get("split_rows", 0)
        widest_row = max(row_seat_counts)
        seat_maps[event["id"]] = [
            {
                "seats": [],
                "has_center_aisle": split_rows == 0 or row_index < split_rows,
                "cross_aisle_before": split_rows > 0 and row_index == split_rows,
                "left_count": (
                    (seat_count + 1) // 2
                    if split_rows == 0 or row_index < split_rows
                    else seat_count
                ),
                "right_count": (
                    seat_count // 2
                    if split_rows == 0 or row_index < split_rows
                    else 0
                ),
                "width_percent": round(seat_count / widest_row * 100, 2),
            }
            for row_index, seat_count in enumerate(row_seat_counts)
        ]
    seats = db.execute(
        """
        SELECT s.id AS seat_id, s.event_id, s.row_num, s.seat_num, s.is_booked,
               b.buyer_name, b.price AS paid_price, e.venue,
               e.price AS back_price, e.price_middle, e.price_front,
               e.discount_percent, r.id AS reservation_id,
               r.discount_percent AS reservation_discount
        FROM seats AS s
        LEFT JOIN bookings AS b ON b.seat_id = s.id
        LEFT JOIN reservations AS r
          ON r.seat_id = s.id AND r.expires_at > datetime('now')
        JOIN events AS e ON e.id = s.event_id
        ORDER BY s.event_id, s.row_num, s.seat_num
        """
    ).fetchall()
    for seat in seats:
        seat_data = dict(seat)
        seat_data["is_reserved"] = seat_data.pop("reservation_id") is not None
        reservation_discount = seat_data.pop("reservation_discount")
        back_price = seat_data.pop("back_price")
        middle_price = seat_data.pop("price_middle")
        front_price = seat_data.pop("price_front")
        venue = seat_data.pop("venue")
        paid_price = seat_data.pop("paid_price")
        base_price = seat_price_for_row(
            back_price,
            middle_price,
            front_price,
            seat_data["row_num"],
            venue,
        )
        seat_data["base_price"] = base_price
        if seat_data["is_booked"]:
            seat_data["discount_percent"] = 0
        elif seat_data["is_reserved"]:
            seat_data["discount_percent"] = reservation_discount
        seat_data["price"] = (
            paid_price if paid_price is not None
            else discounted_seat_price(base_price, seat_data["discount_percent"])
        )
        seat_data["price_tier"] = seat_price_tier_for_row(
            venue,
            seat_data["row_num"],
        )
        seat_maps[seat["event_id"]][seat["row_num"] - 1]["seats"].append(seat_data)

    checked_in_tickets = {event["id"]: [] for event in events}
    for ticket in db.execute(
        """
        SELECT b.event_id, b.ticket_code, b.buyer_name, b.checked_in_at,
               s.row_num, s.seat_num
        FROM bookings AS b
        JOIN seats AS s ON s.id = b.seat_id
        WHERE b.checked_in_at IS NOT NULL
        ORDER BY b.checked_in_at DESC, b.id DESC
        """
    ):
        checked_in_tickets[ticket["event_id"]].append(ticket)

    edit_event = None
    edit_id_raw = request.args.get("edit_id")
    if edit_id_raw:
        try:
            edit_id = _parse_id(edit_id_raw, "мероприятия")
        except ValueError as exc:
            abort(400, description=str(exc))
        edit_event = fetch_event(db, edit_id)

    return render_template(
        "admin.html",
        csrf_token=_csrf_token(),
        events=events,
        edit_event=edit_event,
        seat_maps=seat_maps,
        checked_in_tickets=checked_in_tickets,
        categories=EVENT_CATEGORIES,
        age_limits=AGE_LIMITS,
        venues=VENUES,
        venue_price_ranges={
            venue: {
                "back": f"{layout['middle_row_end'] + 1}–{len(layout['row_seat_counts'])}",
                "middle": f"{layout['front_row_end'] + 1}–{layout['middle_row_end']}",
                "front": f"1–{layout['front_row_end']}",
            }
            for venue, layout in VENUE_LAYOUTS.items()
        },
    )


@admin.route("/events", methods=["POST"])
@admin_required
def create_event_route():
    _check_csrf()
    try:
        values = _event_values()
        poster_image = _save_poster_image()
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(_dashboard_url())

    event_id = None
    try:
        event_id = create_event(get_db(), *values, poster_image=poster_image)
    finally:
        if event_id is None:
            _remove_poster_image(poster_image)
    flash("Мероприятие добавлено; для него созданы места.", "success")
    return redirect(_dashboard_url(), code=303)


@admin.route("/events/<int:event_id>/edit", methods=["POST"])
@admin_required
def edit_event_route(event_id):
    _check_csrf()
    db = get_db()
    event = fetch_event(db, event_id)
    try:
        values = _event_values()
        poster_image = _save_poster_image()
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(_dashboard_url(edit_id=event["id"]))

    updated = False
    try:
        try:
            updated = update_event(
                db,
                event_id,
                *values,
                poster_image=poster_image,
            )
        finally:
            if not updated:
                _remove_poster_image(poster_image)
    except VenueChangeBlocked:
        flash("Нельзя менять место проведения, пока у события есть брони.", "error")
        return redirect(_dashboard_url(edit_id=event_id))
    if not updated:
        abort(404)
    if poster_image:
        _remove_poster_image(event["poster_image"])
    flash("Данные мероприятия обновлены.", "success")
    return redirect(_dashboard_url(), code=303)


@admin.route("/events/<int:event_id>/delete", methods=["POST"])
@admin_required
def delete_event_route(event_id):
    _check_csrf()
    event = fetch_event(get_db(), event_id)
    if not remove_event(get_db(), event_id):
        abort(404)
    _remove_poster_image(event["poster_image"])
    flash("Мероприятие и все связанные брони удалены.", "success")
    return redirect(_dashboard_url(), code=303)


@admin.route("/events/<int:event_id>/seats", methods=["POST"])
@admin_required
def assign_seat_route(event_id):
    wants_json = request.accept_mimetypes.best == "application/json"
    if not _csrf_is_valid():
        if wants_json:
            return jsonify(error="Сеанс устарел. Обновите страницу и попробуйте снова."), 400
        _check_csrf()
    db = get_db()
    event = fetch_event(db, event_id)
    try:
        seat_id = _parse_id(request.form.get("seat_id", ""), "места")
    except ValueError as exc:
        if wants_json:
            return jsonify(error=str(exc)), 400
        flash(str(exc), "error")
        return redirect(_dashboard_url())

    name = normalize_name(request.form.get("buyer_name", ""))
    phone = normalize_phone(request.form.get("buyer_phone", ""))
    email = normalize_email(request.form.get("buyer_email", ""))
    if name is None or phone is None or email is None:
        if wants_json:
            return jsonify(error="Проверьте имя, телефон и электронную почту покупателя."), 400
        flash("Проверьте имя, телефон и электронную почту покупателя.", "error")
        return redirect(_dashboard_url())

    try:
        ticket_code = book_seat(db, event_id, seat_id, name, phone, email)
    except SeatUnavailable:
        if wants_json:
            return jsonify(error="Место уже занято или зарезервировано."), 409
        flash("Место уже занято или не относится к этому мероприятию.", "error")
        return redirect(_dashboard_url())

    ticket = db.execute(
        """
        SELECT b.ticket_uuid, b.price, s.row_num, s.seat_num
        FROM bookings AS b
        JOIN seats AS s ON s.id = b.seat_id
        WHERE b.event_id = ? AND b.ticket_code = ?
        """,
        (event_id, ticket_code),
    ).fetchone()
    order = {
        "buyer_name": name,
        "total": ticket["price"],
        "tickets": [{
            "ticket_uuid": ticket["ticket_uuid"],
            "ticket_code": ticket_code,
            "price": ticket["price"],
            "row_num": ticket["row_num"],
            "seat_num": ticket["seat_num"],
        }],
    }
    email_sent = True
    try:
        send_ticket_email(email, dict(event), order)
    except (OSError, RuntimeError, ValueError, smtplib.SMTPException):
        current_app.logger.exception("Failed to email manually assigned ticket")
        email_sent = False

    if wants_json:
        return jsonify(
            ticket_code=ticket_code,
            ticket_uuid=ticket["ticket_uuid"],
            ticket_url=url_for("main.ticket_page", ticket_code=ticket_code),
            qr_url=url_for("main.ticket_qr", ticket_uuid=ticket["ticket_uuid"]),
            price=ticket["price"],
            row_num=ticket["row_num"],
            seat_num=ticket["seat_num"],
            buyer_name=name,
            buyer_email=email,
            email_sent=email_sent,
        )

    if email_sent:
        flash(f"Место назначено. Билет отправлен на {email}. Код: {ticket_code}", "success")
    else:
        flash(
            f"Билет создан, но письмо на {email} отправить не удалось. Код: {ticket_code}",
            "error",
        )
    return redirect(_dashboard_url(), code=303)


@admin.route("/events/<int:event_id>/discount", methods=["POST"])
@admin_required
def set_event_discount_route(event_id):
    wants_json = request.accept_mimetypes.best == "application/json"
    if not _csrf_is_valid():
        if wants_json:
            return jsonify(error="Сеанс устарел. Обновите страницу и попробуйте снова."), 400
        _check_csrf()

    db = get_db()
    fetch_event(db, event_id)
    raw_discount = request.form.get("discount_percent", "")
    if not re.fullmatch(r"[0-9]{1,3}", raw_discount) or int(raw_discount) > 100:
        message = "Укажите скидку целым числом от 0 до 100 процентов."
        if wants_json:
            return jsonify(error=message), 400
        flash(message, "error")
        return redirect(_dashboard_url())

    discount_percent = int(raw_discount)
    available_seats = set_event_discount(db, event_id, discount_percent)
    message = (
        f"Скидка {discount_percent}% установлена для новых покупок; "
        f"доступно мест: {available_seats}."
        if discount_percent
        else f"Скидка снята для новых покупок; доступно мест: {available_seats}."
    )
    if wants_json:
        return jsonify(
            message=message,
            discount_percent=discount_percent,
            available_seats=available_seats,
        )
    flash(message, "success")
    return redirect(_dashboard_url(), code=303)


@admin.route(
    "/events/<int:event_id>/seats/<int:seat_id>/owner",
    methods=["POST"],
)
@admin_required
def edit_seat_owner_route(event_id, seat_id):
    _check_csrf()
    if seat_id > MAX_SQLITE_INT:
        abort(404)
    db = get_db()
    fetch_event(db, event_id)
    name = normalize_name(request.form.get("buyer_name", ""))
    phone = normalize_phone(request.form.get("buyer_phone", ""))
    if name is None or phone is None:
        flash("Проверьте имя и телефон владельца места.", "error")
        return redirect(_dashboard_url())
    if not update_booking_owner(db, event_id, seat_id, name, phone):
        abort(404)
    flash("Данные владельца места обновлены.", "success")
    return redirect(_dashboard_url(), code=303)


@admin.route(
    "/events/<int:event_id>/seats/<int:seat_id>/release",
    methods=["POST"],
)
@admin_required
def release_seat_route(event_id, seat_id):
    _check_csrf()
    if seat_id > MAX_SQLITE_INT:
        abort(404)
    db = get_db()
    fetch_event(db, event_id)
    if not release_seat(db, event_id, seat_id):
        abort(404)
    flash("Бронь отменена, место снова свободно.", "success")
    return redirect(_dashboard_url(), code=303)
