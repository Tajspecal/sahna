import os


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "tickets.db")

ROWS_PER_HALL = 20
SEATS_PER_ROW = 20
MAX_SQLITE_INT = 2**63 - 1
DEFAULT_VENUE = "Касри Джавонон Худжанд"
FRONT_ROW_END = 7
MIDDLE_ROW_END = 14
PRICE_TIER_INCREMENT = 100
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
