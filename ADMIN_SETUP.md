# Admin panel setup

The admin panel is available at `http://127.0.0.1:5000/admin`. The app reads
settings from a local `.env` file when it starts. Copy `.env.example` to `.env`,
then set these values:

- `SECRET_KEY`: a persistent, randomly generated Flask session-signing key.
- `ADMIN_USERNAME`: the admin login.
- `ADMIN_PASSWORD`: an admin password of at least 4 characters. A longer,
  unique password is strongly recommended.

Generate a signing key in PowerShell:

```powershell
Copy-Item .env.example .env
python -c "import secrets; print(secrets.token_hex(32))"
notepad .env
```

Put the generated key in `SECRET_KEY`, choose a login and a unique password,
then save `.env`. Install dependencies with `pip install -r requirements.txt`.
If the app is already running, stop it with `Ctrl+C` and restart it using
`python app.py`. Startup initializes the local database and applies schema
migrations.

Keep `.env` private and never commit it; it is excluded by `.gitignore`.
Environment variables already set in the process take precedence over values
in `.env`.
When serving the site over HTTPS, set `SESSION_COOKIE_SECURE=1` before startup.
The development server binds to `127.0.0.1`; do not expose it directly to the
public internet.

The admin can add, edit, and delete catalog events. Deleting an event also
deletes its bookings and invalidates their ticket codes.

Choose `Касри Джавонон Худжанд` or `Кохи Суруш Душанбе` in the event form.
Set separate prices in somoni for rear, middle, and front rows; prices must
increase from rear to front. The first venue has 20 rows with ranges 15–20,
8–14, and 1–7. The second has an approximate 22-row layout with a center
aisle, a 40 m-wide room, a 36 m-wide stage, and ranges 17–22, 13–16, and
1–12. Duration is entered in minutes, and age limits are selected from 0+,
6+, 12+, 16+, and 18+.

An optional promo image can be uploaded for each event (PNG, JPEG, GIF, or
WebP, up to 5 MB). It is used on the catalog card and the event screen; leaving
the upload empty while editing keeps the current image.

In the admin seating map, select a free seat to assign it to a buyer. Enter the
buyer's name, phone number, and email address. The generated ticket and QR code
are sent to that email and also appear in the panel. Email delivery requires
`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, and `MAIL_FROM` in `.env`.
The discount control sets a percentage for all currently available seats at
that event. A value of `0` removes the discount. Discounts affect future
purchases only; prices on already purchased tickets are retained. The public
event cards show the discount percentage and reduced starting price.
