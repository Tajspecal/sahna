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

from config import MAX_SQLITE_INT
from database import (
    SeatUnavailable,
    book_seat,
    create_event,
    delete_event as remove_event,
    fetch_event,
    get_db,
    release_seat,
    update_booking_owner,
    update_event,
)
from validation import normalize_name, normalize_phone


admin = Blueprint("admin", __name__, url_prefix="/admin")


def _ensure_admin_configured():
    required = ("SECRET_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD")
    if any(not isinstance(current_app.config.get(key), str) or not current_app.config[key]
           for key in required):
        abort(
            503,
            description=(
                "Админка не настроена. Задайте SECRET_KEY, ADMIN_USERNAME "
                "и ADMIN_PASSWORD в переменных окружения."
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
    venue = request.form.get("venue", "").strip()
    event_date = request.form.get("event_date", "")
    price_raw = request.form.get("price", "")

    if not title or len(title) > 120:
        raise ValueError("Название должно содержать от 1 до 120 символов.")
    if category not in ("Концерт", "Театр"):
        raise ValueError("Выберите допустимую категорию.")
    if not venue or len(venue) > 200:
        raise ValueError("Укажите место проведения (до 200 символов).")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", event_date):
        raise ValueError("Укажите дату и время мероприятия.")
    try:
        normalized_date = datetime.strptime(event_date, "%Y-%m-%dT%H:%M")
    except ValueError as exc:
        raise ValueError("Укажите корректные дату и время.") from exc
    if not re.fullmatch(r"[0-9]{1,18}", price_raw):
        raise ValueError("Цена должна быть целым числом не меньше нуля.")
    price = int(price_raw)
    if price > MAX_SQLITE_INT:
        raise ValueError("Цена слишком велика.")

    return title, category, venue, normalized_date.strftime("%Y-%m-%d %H:%M"), price


def _dashboard_url(event_id=None, edit_id=None):
    values = {}
    if event_id is not None:
        values["event_id"] = event_id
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

    selected_event_id = None
    event_id_raw = request.args.get("event_id")
    if event_id_raw:
        try:
            selected_event_id = _parse_id(event_id_raw, "мероприятия")
        except ValueError as exc:
            abort(400, description=str(exc))

    edit_event = None
    edit_id_raw = request.args.get("edit_id")
    if edit_id_raw:
        try:
            edit_id = _parse_id(edit_id_raw, "мероприятия")
        except ValueError as exc:
            abort(400, description=str(exc))
        edit_event = fetch_event(db, edit_id)
        if selected_event_id is None:
            selected_event_id = edit_id

    if selected_event_id is None and events:
        selected_event_id = events[0]["id"]

    managed_event = None
    available_seats = []
    occupied_seats = []
    if selected_event_id is not None:
        managed_event = fetch_event(db, selected_event_id)
        available_seats = db.execute(
            "SELECT id, row_num, seat_num FROM seats "
            "WHERE event_id = ? AND is_booked = 0 ORDER BY row_num, seat_num",
            (selected_event_id,),
        ).fetchall()
        occupied_seats = db.execute(
            """
            SELECT s.id, s.row_num, s.seat_num, b.ticket_code,
                   b.buyer_name, b.buyer_phone
            FROM seats AS s
            LEFT JOIN bookings AS b ON b.seat_id = s.id
            WHERE s.event_id = ? AND s.is_booked = 1
            ORDER BY s.row_num, s.seat_num
            """,
            (selected_event_id,),
        ).fetchall()

    return render_template(
        "admin.html",
        csrf_token=_csrf_token(),
        events=events,
        edit_event=edit_event,
        managed_event=managed_event,
        selected_event_id=selected_event_id,
        available_seats=available_seats,
        occupied_seats=occupied_seats,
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

    event_id = create_event(get_db(), *values)
    flash("Мероприятие добавлено; для него созданы места.", "success")
    return redirect(_dashboard_url(event_id=event_id), code=303)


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
        return redirect(_dashboard_url(event_id=event_id, edit_id=event["id"]))

    if not update_event(db, event_id, *values):
        abort(404)
    flash("Данные мероприятия обновлены.", "success")
    return redirect(_dashboard_url(event_id=event_id), code=303)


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
        return redirect(_dashboard_url(event_id=event_id))

    name = normalize_name(request.form.get("buyer_name", ""))
    phone = normalize_phone(request.form.get("buyer_phone", ""))
    if name is None or phone is None:
        flash("Проверьте имя и телефон владельца места.", "error")
        return redirect(_dashboard_url(event_id=event_id))

    try:
        ticket_code = book_seat(db, event_id, seat_id, name, phone)
    except SeatUnavailable:
        flash("Место уже занято или не относится к этому мероприятию.", "error")
        return redirect(_dashboard_url(event_id=event_id))

    flash(f"Место назначено. Код билета: {ticket_code}", "success")
    return redirect(_dashboard_url(event_id=event_id), code=303)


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
        return redirect(_dashboard_url(event_id=event_id))
    if not update_booking_owner(db, event_id, seat_id, name, phone):
        abort(404)
    flash("Данные владельца места обновлены.", "success")
    return redirect(_dashboard_url(event_id=event_id), code=303)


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
    return redirect(_dashboard_url(event_id=event_id), code=303)
