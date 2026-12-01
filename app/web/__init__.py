import os

from dotenv import load_dotenv
from flask import Flask
from flask_wtf.csrf import CSRFProtect

from app.core.analysis import strip_direction_controls
from app.storage.db import DEFAULT_DATABASE_URL, get_engine

csrf = CSRFProtect()

# Second line of defence against XSS before AI output is shown (stage 6). The app has no inline
# style or script and loads nothing from outside (fonts are local), so 'self' is enough.
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


def add_security_headers(response):
    response.headers.update(SECURITY_HEADERS)
    return response


def clean_bidi(text):
    """For display only: text without the characters that reverse its direction. The stored text keeps them."""
    return strip_direction_controls(text)[0]


def create_app(database_url=None):
    load_dotenv()  # reads .env if present; variables already set are not overridden

    app = Flask(__name__)
    url = database_url or os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
    app.config["ENGINE"] = get_engine(url)

    secret_key = os.environ.get("SECRET_KEY")
    if not secret_key:
        raise RuntimeError("SECRET_KEY is not set: copy .env.example to .env and set a value")
    app.config["SECRET_KEY"] = secret_key
    # A form-encoded 200,000-character thread is ~1.2 MB in Hebrew and ~2.4 MB in emoji; refuse far more.
    app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 * 1024
    app.config["WTF_CSRF_TIME_LIMIT"] = None  # token lives as long as the session
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    csrf.init_app(app)
    app.after_request(add_security_headers)
    app.add_template_filter(clean_bidi)

    from app.web.routes import bp

    app.register_blueprint(bp)
    return app
