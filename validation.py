import re
import unicodedata


def normalize_name(raw):
    name = " ".join(unicodedata.normalize("NFC", raw).split())
    pattern = r"[^\W\d_]+(?:[ .'’\-]+[^\W\d_]+)*\.?"
    if 2 <= len(name) <= 60 and re.fullmatch(pattern, name):
        return name
    return None


def normalize_phone(raw):
    raw = raw.strip()
    if not re.fullmatch(r"\+?[0-9 ()\-]{9,25}", raw):
        return None
    digits = re.sub(r"[^0-9]", "", raw)
    if len(digits) == 9 and not raw.startswith("+"):
        digits = "992" + digits
    if len(digits) == 12 and digits.startswith("992"):
        return "+" + digits
    return None


def normalize_email(raw):
    email = unicodedata.normalize("NFC", raw.strip()).lower()
    if len(email) > 254:
        return None
    if not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9.-]+\.[a-z]{2,63}", email):
        return None
    return email
