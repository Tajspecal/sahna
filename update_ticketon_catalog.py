import json
import sqlite3
from pathlib import Path

from config import DB_PATH, VENUE_LAYOUTS
from database import insert_event_seats


ROOT = Path(__file__).resolve().parent
CATALOG = ROOT / "ticketon_events.json"

FRESH_EVENTS = [
    ("New Year's Miracle", "Театр", "Кохи Суруш Душанбе", "2026-12-26 10:00", 66, 6, "uploads/posters/ticketon_fresh_tckt2-novogodnee-chudo.jpg"),
    ("Melodies of the New Year's Ball", "Концерт", "Кохи Суруш Душанбе", "2026-12-29 18:00", 110, 6, "uploads/posters/ticketon_fresh_tckt2-melodii-novogodnego-bala.jpg"),
    ("Fairy Tale Stream", "Театр", "Кохи Суруш Душанбе", "2026-12-27 12:00", 39, 0, "uploads/posters/ticketon_fresh_tckt2-skazochnyy-strim.jpg"),
    ("Снежинка, которая мечтала о празднике", "Театр", "Кохи Суруш Душанбе", "2026-12-27 11:00", 25, 0, "uploads/posters/ticketon_fresh_tckt2-snezhinka-kotoraya-mechtala-o-prazdnike.jpg"),
    ("Новогоднее шоу «Мечты, меняющие мир 2: В поисках призвания»", "Шоу", "Кохи Суруш Душанбе", "2026-12-27 11:00", 130, 0, "uploads/posters/ticketon_fresh_tckt2-novogodnee-shou-mechty-menyayuschie-mir-2-v-poiskah-prizvaniya.jpg"),
    ("Avengers: Doomsday", "Кино", "Кохи Суруш Душанбе", "2027-01-07 15:30", 60, 16, "uploads/posters/ticketon_fresh_mstiteli-doktor-dum-tj.jpg"),
    ("Focker In-Law", "Кино", "Кохи Суруш Душанбе", "2026-12-26 18:10", 30, 16, "uploads/posters/ticketon_fresh_znakomstvo-s-fakerami-novaya-glava-tj.jpg"),
    ("Winter in Prostokvashino", "Кино", "Кохи Суруш Душанбе", "2026-12-26 12:25", 30, 6, "uploads/posters/ticketon_fresh_zima-v-prostokvashino-tj.jpg"),
    ("Ghost Soldier", "Кино", "Кохи Суруш Душанбе", "2026-12-26 12:00", 40, 18, "uploads/posters/ticketon_fresh_prizrachnyy-soldat-tj.jpg"),
    ("Violent Night 2", "Кино", "Кохи Суруш Душанбе", "2026-12-25 22:35", 30, 18, "uploads/posters/ticketon_fresh_zhestokaya-noch-2-tj.jpg"),
    ("Tenung", "Кино", "Кохи Суруш Душанбе", "2026-12-25 22:40", 40, 18, "uploads/posters/ticketon_fresh_zhenschina-v-chernom-vosstavshaya-tj.jpg"),
    ("Kid-E-Cats. Faraway Lands", "Кино", "Кохи Суруш Душанбе", "2026-12-26 10:30", 40, 6, "uploads/posters/ticketon_fresh_tri-kota-dalnie-strany-tj.jpg"),
    ("Hexed", "Кино", "Кохи Суруш Душанбе", "2026-12-26 10:15", 30, 6, "uploads/posters/ticketon_fresh_billi-i-mir-magii-tj.jpg"),
    ("Gastro Dinner at 28 Monkeys in collaboration with Bazar Tashkent", "Досуг и развлечения", "Кохи Суруш Душанбе", "2027-01-05 16:00", 1200, 0, "uploads/posters/ticketon_fresh_tckt2-gastrouzhin-v-28-monkeys-v-kollaboratsii-s-bazar-tashkent.jpg"),
]

FRESH_DUPLICATES = {
    "National Museum of Tajikistan": ("2026-12-26 08:00", "uploads/posters/ticketon_fresh_tckt2-natsionalnyy-muzey-tadzhikistana.jpg"),
    "National Museum of Antiquities of Tajikistan": ("2026-12-25 09:00", "uploads/posters/ticketon_fresh_tckt2-natsionalnyy-muzey-drevnostey-tadzhikistana.jpg"),
    "M. S. Andreev Museum of Ethnography": ("2026-12-25 10:00", "uploads/posters/ticketon_fresh_tckt2-muzey-etnografii-im-m-s-andreeva.jpg"),
    "Contact Zoo Dushanbe": ("2026-12-25 10:00", "uploads/posters/ticketon_fresh_tckt2-kontaktnyy-zoopark-dushanbe.jpg"),
}


def to_catalog(row):
    title, category, venue, event_date, price, age_limit, poster = row
    return {
        "title": title,
        "category": category,
        "venue": venue,
        "event_date": event_date,
        "price": price,
        "age_limit": age_limit,
        "poster_image": poster,
    }


catalog = json.loads(CATALOG.read_text(encoding="utf-8-sig"))
catalog_by_title = {event["title"]: event for event in catalog}

for title, (event_date, poster) in FRESH_DUPLICATES.items():
    if title in catalog_by_title:
        catalog_by_title[title]["event_date"] = event_date
        catalog_by_title[title]["poster_image"] = poster

for row in FRESH_EVENTS:
    event = to_catalog(row)
    if event["title"] not in catalog_by_title:
        catalog.append(event)
        catalog_by_title[event["title"]] = event
    else:
        catalog_by_title[event["title"]].update(event)

for event in catalog:
    age_limit = event.get("age_limit")
    if age_limit not in (None, 0, 6, 12, 16, 18):
        event["age_limit"] = 6 if age_limit in (5, 6) else 16 if age_limit == 14 else 0

CATALOG.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

connection = sqlite3.connect(DB_PATH)
connection.execute("PRAGMA foreign_keys = ON")
connection.row_factory = sqlite3.Row

try:
    for event in FRESH_EVENTS:
        catalog_event = to_catalog(event)
        existing = connection.execute(
            "SELECT id FROM events WHERE title = ?",
            (catalog_event["title"],),
        ).fetchone()
        if existing is not None:
            continue
        cursor = connection.execute(
            "INSERT INTO events "
            "(title, category, venue, event_date, price, price_middle, "
            "price_front, duration_minutes, age_limit, poster_image) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)",
            (
                catalog_event["title"],
                catalog_event["category"],
                catalog_event["venue"],
                catalog_event["event_date"],
                catalog_event["price"],
                catalog_event["price"],
                catalog_event["price"],
                catalog_event["age_limit"],
                catalog_event["poster_image"],
            ),
        )
        insert_event_seats(connection, cursor.lastrowid, catalog_event["venue"])

    for title, (event_date, poster) in FRESH_DUPLICATES.items():
        connection.execute(
            "UPDATE events SET event_date = ?, poster_image = ? WHERE title = ?",
            (event_date, poster, title),
        )
    connection.commit()
finally:
    connection.close()

print(f"Catalog now has {len(catalog)} events")
