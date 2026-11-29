# Admin panel setup

The admin panel is available at `http://127.0.0.1:5000/admin`. It is disabled
until all three environment variables are set:

- `SECRET_KEY`: a persistent, randomly generated Flask session-signing key.
- `ADMIN_USERNAME`: the admin login.
- `ADMIN_PASSWORD`: an admin password of at least 4 characters. A longer,
  unique password is strongly recommended.

For a local PowerShell session, set them without putting the password in the
command history:

```powershell
if (-not $env:SECRET_KEY) {
    $env:SECRET_KEY = python -c "import secrets; print(secrets.token_hex(32))"
}
$env:ADMIN_USERNAME = Read-Host "Admin login"
$env:ADMIN_PASSWORD = python -c "import getpass; print(getpass.getpass('Admin password: '))"
python app.py
```

If the app is already running, stop it with `Ctrl+C` before starting it again
with these variables.

The conditional reuses the key when restarting from the same PowerShell window.
If you need to reuse it in a new window, configure it as a Windows user
environment variable. Never commit these values.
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
