from datetime import datetime

from config import MONTHS, WEEKDAYS


def ru_date(value):
    moment = datetime.strptime(value, "%Y-%m-%d %H:%M")
    return f"{moment.day} {MONTHS[moment.month - 1]} {moment.year}, {moment:%H:%M}"


def date_parts(value):
    moment = datetime.strptime(value, "%Y-%m-%d %H:%M")
    return {
        "day": moment.day,
        "month": MONTHS[moment.month - 1],
        "weekday": WEEKDAYS[moment.weekday()],
        "time": f"{moment:%H:%M}",
    }


def free_seats_label(count):
    if count == 0:
        return "Свободных мест нет"
    if count % 10 == 1 and count % 100 != 11:
        return f"{count} свободное место"
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return f"{count} свободных места"
    return f"{count} свободных мест"


def duration_label(minutes):
    if not minutes:
        return "Не указана"
    hours, remainder = divmod(minutes, 60)
    if hours and remainder:
        return f"{hours} ч {remainder} мин"
    if hours:
        return f"{hours} ч"
    return f"{remainder} мин"


def register_template_filters(app):
    app.template_filter("ru_date")(ru_date)
    app.template_filter("date_parts")(date_parts)
    app.template_filter("free_seats_label")(free_seats_label)
    app.template_filter("duration_label")(duration_label)
