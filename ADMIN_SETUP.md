# Admin panel setup

The admin panel is available at `http://127.0.0.1:5000/admin`. It is disabled
until all three environment variables are set:

- `SECRET_KEY`: a persistent, randomly generated Flask session-signing key.
- `ADMIN_USERNAME`: the admin login.
- `ADMIN_PASSWORD`: the admin password.

For a local PowerShell session, set them without putting the password in the
command history:

```powershell
$env:SECRET_KEY = python -c "import secrets; print(secrets.token_hex(32))"
$env:ADMIN_USERNAME = Read-Host "Admin login"
$env:ADMIN_PASSWORD = python -c "import getpass; print(getpass.getpass('Admin password: '))"
python app.py
```

Keep the same `SECRET_KEY` between restarts and never commit these values.
When serving the site over HTTPS, set `SESSION_COOKIE_SECURE=1` before startup.
The development server binds to `127.0.0.1`; do not expose it directly to the
public internet.

The admin can add and edit events, assign a person to a free seat (which creates
a regular ticket and code), change ticket-owner details, and cancel a booking.
Deleting an event also deletes its bookings and invalidates their ticket codes.
