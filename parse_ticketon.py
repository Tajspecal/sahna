"""Fetch and parse the public Ticketon homepage catalog."""

import argparse
import html
import json
import re
import sys
import urllib.request
from html.parser import HTMLParser
from pathlib import Path


DEFAULT_URL = "https://ticketon.tj/en"
DEFAULT_VENUE = "Кохи Суруш Душанбе"

CATEGORY_MAP = {
    "cinema": "Кино",
    "concerts": "Концерт",
    "theatres": "Театр",
    "children": "Для детей",
    "entertainment": "Досуг и развлечения",
    "shows": "Шоу",
    "knowledge-skills": "Знания и навыки",
    "museums": "Музеи и выставки",
}

MONTHS = {
    "January": 1,
    "February": 2,
    "March": 3,
    "April": 4,
    "May": 5,
    "June": 6,
    "July": 7,
    "August": 8,
    "September": 9,
    "October": 10,
    "November": 11,
    "December": 12,
}


class CatalogParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.cards = {}
        self._anchor = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and "/event/" in attrs.get("href", ""):
            href = attrs["href"]
            self._anchor = {"href": href, "text": [], "images": []}
        if tag == "img" and self._anchor is not None:
            self._anchor["images"].append({
                "src": attrs.get("src") or attrs.get("data-src"),
                "alt": attrs.get("alt"),
            })

    def handle_data(self, data):
        if self._anchor is not None:
            text = " ".join(data.split())
            if text:
                self._anchor["text"].append(text)

    def handle_endtag(self, tag):
        if tag == "a" and self._anchor is not None:
            href = self._anchor["href"]
            if href not in self.cards:
                self.cards[href] = self._anchor
            self._anchor = None


def fetch_url(url):
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8", errors="replace")


def normalize_text(text):
    return html.unescape(re.sub(r"\s+", " ", text).strip())


def parse_event_date(text, year):
    match = re.search(
        r"(\d{1,2})\s+(January|February|March|April|May|June|July|August|"
        r"September|October|November|December),?\s+(\d{1,2}:\d{2})",
        text,
        re.IGNORECASE,
    )
    if not match:
        return None
    month_name = match.group(2).title()
    month = MONTHS.get(month_name)
    if month is None:
        return None
    return f"{year}-{month:02d}-{int(match.group(1)):02d} {match.group(3)}"


def parse_price(text):
    free_match = re.search(r"\bFree\b", text, re.IGNORECASE)
    if free_match:
        return 0
    match = re.search(r"(?:From\s+)?TJS[\s\u00a0]*([0-9][0-9,\s]*)", text, re.I)
    if not match:
        return None
    return int(re.sub(r"[^\d]", "", match.group(1)))


def parse_age(text):
    match = re.search(r"\b(\d{1,2})\+", text)
    if not match:
        return 0
    age = int(match.group(1))
    return age if age in (0, 6, 12, 16, 18) else 0


def parse_catalog(html_text, year):
    parser = CatalogParser()
    parser.feed(html_text)
    events = []
    seen = set()

    for href, card in parser.cards.items():
        if href in seen:
            continue
        seen.add(href)

        text = normalize_text(" ".join(card["text"]))
        image = next((item for item in card["images"] if item.get("src")), {})
        title = normalize_text(image.get("alt") or "")
        if not title:
            for candidate in card["text"]:
                candidate = normalize_text(candidate)
                if candidate and not re.fullmatch(r"(?:\d+\+|Buy tickets|Free|TJS.*)", candidate, re.I):
                    title = candidate
                    break

        path_parts = [part for part in href.split("/") if part]
        category_key = path_parts[-3] if len(path_parts) >= 3 and path_parts[-2] == "event" else ""
        category = CATEGORY_MAP.get(category_key)
        if category is None:
            for part in path_parts:
                if part in CATEGORY_MAP:
                    category = CATEGORY_MAP[part]
                    break
        event_date = parse_event_date(text, year)
        price = parse_price(text)
        if not title or event_date is None or price is None:
            continue

        slug = re.sub(r"[^a-z0-9]+", "-", Path(href).name.lower()).strip("-")
        events.append({
            "title": title,
            "category": category or "Досуг и развлечения",
            "venue": DEFAULT_VENUE,
            "event_date": event_date,
            "price": price,
            "age_limit": parse_age(text),
            "poster_image": f"uploads/posters/ticketon_{slug}.jpg",
            "_source_url": "https://ticketon.tj" + href if href.startswith("/") else href,
            "_poster_url": image.get("src"),
        })

    events.sort(key=lambda event: event["event_date"])
    return events


def main():
    parser = argparse.ArgumentParser(description=__file__)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--html-file")
    parser.add_argument("--output", default="ticketon_events.parsed.json")
    parser.add_argument("--year", type=int)
    args = parser.parse_args()

    year = args.year
    if year is None:
        import datetime
        year = datetime.datetime.now().year

    try:
        html_text = (
            Path(args.html_file).read_text(encoding="utf-8")
            if args.html_file
            else fetch_url(args.url)
        )
    except Exception as exc:
        print(f"Failed to fetch Ticketon: {exc}", file=sys.stderr)
        return 1

    events = parse_catalog(html_text, year)
    output = Path(args.output)
    output.write_text(json.dumps(events, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Parsed {len(events)} events to {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
