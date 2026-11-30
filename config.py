import os


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "tickets.db")

ROWS_PER_HALL = 18
SEATS_PER_ROW = 35
MAX_SQLITE_INT = 2**63 - 1
DEFAULT_VENUE = "Касри Джавонон Худжанд"
KOHISURUSH_VENUE = "Кохи Суруш Душанбе"
DEFAULT_ROW_SEAT_COUNTS = (32,) * 7 + (35,) * 11
KOHISURUSH_ROW_SEAT_COUNTS = (
    20, 22, 24, 26, 28, 30, 32, 34, 34, 34, 34,
    34, 34, 34, 34, 34, 34, 34, 34, 34, 32, 30,
)
VENUE_LAYOUTS = {
    DEFAULT_VENUE: {
        "row_seat_counts": DEFAULT_ROW_SEAT_COUNTS,
        "front_row_end": 4,
        "middle_row_end": 14,
        "split_rows": 7,
        "room_width": 40,
        "stage_width": 36,
    },
    KOHISURUSH_VENUE: {
        "row_seat_counts": KOHISURUSH_ROW_SEAT_COUNTS,
        "front_row_end": 4,
        "middle_row_end": 16,
        "split_rows": 0,
        "room_width": 40,
        "stage_width": 36,
    },
}
VENUES = tuple(VENUE_LAYOUTS)
MAX_DURATION_MINUTES = 1440

EVENT_CATEGORIES = (
    "Кино",
    "Концерт",
    "Театр",
    "Для детей",
    "Досуг и развлечения",
    "Шоу",
    "Знания и навыки",
    "Музеи и выставки",
)

AGE_LIMITS = (0, 6, 12, 16, 18)

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

MONTHS = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)

WEEKDAYS = (
    "понедельник", "вторник", "среда", "четверг",
    "пятница", "суббота", "воскресенье",
)
