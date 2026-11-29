import hmac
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
    DEFAULT_VENUE,
    EVENT_CATEGORIES,
    MAX_DURATION_MINUTES,
    MAX_SQLITE_INT,
    ROWS_PER_HALL,
)
from database import (
    SeatUnavailable,
    book_seat,
    create_event,
    delete_event as remove_event,
    fetch_event,
    get_db,
    release_seat,
    seat_price_for_row,
    update_booking_owner,
    update_event,
)
from validation import normalize_name, normalize_phone


admin = Blueprint("admin", __name__, url_prefix="/admin")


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
    if venue != DEFAULT_VENUE:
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
    if not re.fullmatch(r"[0-9]{1,4}", duration_raw):
        raise ValueError("Укажите длительность в минутах.")
    duration_minutes = int(duration_raw)
    if not 1 <= duration_minutes <= MAX_DURATION_MINUTES:
        raise ValueError("Длительность должна быть от 1 до 1440 минут.")
    if not re.fullmatch(r"[0-9]{1,2}", age_raw):
        raise ValueError("Выберите возрастное ограничение.")
    age_limit = int(age_raw)
    if age_limit not in AGE_LIMITS:
        raise ValueError("Выберите допустимое возрастное ограничение.")

    return (
        title,
        category,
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

    seat_maps = {
        event["id"]: [[] for _ in range(ROWS_PER_HALL)]
        for event in events
    }
    seats = db.execute(
        """
        SELECT s.event_id, s.row_num, s.seat_num, s.is_booked,
               b.buyer_name, b.price AS paid_price, e.price AS back_price,
               e.price_middle, e.price_front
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
        paid_price = seat_data.pop("paid_price")
        seat_data["price"] = (
            paid_price
            if paid_price is not None
            else seat_price_for_row(
                back_price,
                middle_price,
                front_price,
                seat_data["row_num"],
            )
        )
        seat_maps[seat["event_id"]][seat["row_num"] - 1].append(seat_data)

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
        fixed_venue=DEFAULT_VENUE,
    )


@admin.route("/events", methods=["POST"])
@admin_required
def create_event_route():
    _check_csrf()
    try:
        values = _event_values()
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(_dashboard_url())

    create_event(get_db(), *values)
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
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(_dashboard_url(edit_id=event["id"]))

    if not update_event(db, event_id, *values):
        abort(404)
    flash("Данные мероприятия обновлены.", "success")
    return redirect(_dashboard_url(), code=303)


@admin.route("/events/<int:event_id>/delete", methods=["POST"])
@admin_required
def delete_event_route(event_id):
    _check_csrf()
    fetch_event(get_db(), event_id)
    if not remove_event(get_db(), event_id):
        abort(404)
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
