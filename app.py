"""Sahna — точка запуска Flask-приложения."""

import os

from dotenv import load_dotenv
from flask import Flask

from admin import admin
from config import DB_PATH
from database import close_db, init_db
from routes import main
from template_filters import register_template_filters


load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY"),
        ADMIN_USERNAME=os.environ.get("ADMIN_USERNAME"),
        ADMIN_PASSWORD=os.environ.get("ADMIN_PASSWORD"),
        DATABASE_PATH=DB_PATH,
        MAX_CONTENT_LENGTH=6 * 1024 * 1024,
        POSTER_UPLOAD_FOLDER=os.path.join(app.static_folder, "uploads", "posters"),
        TEMPLATES_AUTO_RELOAD=True,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE") == "1",
    )
    if test_config:
        app.config.update(test_config)

    app.register_blueprint(main)
    app.register_blueprint(admin)
    app.teardown_appcontext(close_db)
    register_template_filters(app)
    init_db(app.config["DATABASE_PATH"])
    return app


app = create_app()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)))
