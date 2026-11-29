import os


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "tickets.db")

ROWS_PER_HALL = 20
SEATS_PER_ROW = 20
MAX_SQLITE_INT = 2**63 - 1

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

MONTHS = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)

WEEKDAYS = (
    "понедельник", "вторник", "среда", "четверг",
    "пятница", "суббота", "воскресенье",
)
