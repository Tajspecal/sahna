import hmac
import math
import os
import re
import secrets
from datetime import datetime
from functools import wraps

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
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
    create_event,
    delete_event as remove_event,
    fetch_event,
    get_db,
    release_seat,
    seat_price_for_row,
    seat_price_tier_for_row,
    update_booking_owner,
    update_event,
)
from validation import normalize_name, normalize_phone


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


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        _ensure_admin_configured()
        if session.get("admin_authenticated") is not True:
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
        row_seat_counts = VENUE_LAYOUTS[event["venue"]]["row_seat_counts"]
        widest_row = max(row_seat_counts)
        seat_maps[event["id"]] = [
            {
                "seats": [],
                "left_count": (seat_count + 1) // 2,
                "right_count": seat_count // 2,
                "width_percent": round(seat_count / widest_row * 100, 2),
            }
            for seat_count in row_seat_counts
        ]
    seats = db.execute(
        """
        SELECT s.event_id, s.row_num, s.seat_num, s.is_booked,
               b.buyer_name, b.price AS paid_price, e.venue,
               e.price AS back_price, e.price_middle, e.price_front
        FROM seats AS s
        LEFT JOIN bookings AS b ON b.seat_id = s.id
        JOIN events AS e ON e.id = s.event_id
        ORDER BY s.event_id, s.row_num, s.seat_num
        """
    ).fetchall()
    for seat in seats:
        seat_data = dict(seat)
        back_price = seat_data.pop("back_price")
        middle_price = seat_data.pop("price_middle")
        front_price = seat_data.pop("price_front")
        venue = seat_data.pop("venue")
        paid_price = seat_data.pop("paid_price")
        seat_data["price"] = (
            paid_price
            if paid_price is not None
            else seat_price_for_row(
                back_price,
                middle_price,
                front_price,
                seat_data["row_num"],
                venue,
            )
        )
        seat_data["price_tier"] = seat_price_tier_for_row(
            venue,
            seat_data["row_num"],
        )
        seat_maps[seat["event_id"]][seat["row_num"] - 1]["seats"].append(seat_data)

    # Match the curved rows and central aisle used by event-scene.js.
    arc_center_z = -32
    first_row_z = 3
    row_depth = 1.15
    seat_spacing = 0.9
    aisle_width = 1.8
    for rows in seat_maps.values():
        for row_index, row in enumerate(rows):
            radius = first_row_z - arc_center_z + row_index * row_depth
            offsets = []
            for seat_index in range(len(row["seats"])):
                if seat_index < row["left_count"]:
                    offset = -(
                        aisle_width / 2
                        + (row["left_count"] - seat_index - 0.5) * seat_spacing
                    )
                else:
                    offset = (
                        aisle_width / 2
                        + (seat_index - row["left_count"] + 0.5) * seat_spacing
                    )
                offsets.append(offset)

            depths = [
                arc_center_z + radius * math.cos(offset / radius)
                for offset in offsets
            ]
            row_center = sum(depths) / len(depths)
            for seat, depth in zip(row["seats"], depths):
                seat["curve_offset"] = round((depth - row_center) * 6, 1)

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
    _check_csrf()
    db = get_db()
    fetch_event(db, event_id)
    try:
        seat_id = _parse_id(request.form.get("seat_id", ""), "места")
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(_dashboard_url())

    name = normalize_name(request.form.get("buyer_name", ""))
    phone = normalize_phone(request.form.get("buyer_phone", ""))
    if name is None or phone is None:
        flash("Проверьте имя и телефон владельца места.", "error")
        return redirect(_dashboard_url())

    try:
        ticket_code = book_seat(db, event_id, seat_id, name, phone)
    except SeatUnavailable:
        flash("Место уже занято или не относится к этому мероприятию.", "error")
        return redirect(_dashboard_url())

    flash(f"Место назначено. Код билета: {ticket_code}", "success")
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
