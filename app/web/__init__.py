import logging
import os
import re

from dotenv import load_dotenv
from flask import Flask
from flask_wtf.csrf import CSRFProtect

from app.core.analysis import strip_direction_controls
from app.core.deadlines import format_display_date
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


# LRM (written with chr() so it stays visible). WhatsApp starts lines with it, and unicode-bidi:
# plaintext takes a line's direction from its first strong character. RLM stays: it makes a
# Hebrew line that opens with a Latin word read right to left.
_LINE_START_LRM = re.compile(f"^{chr(0x200E)}+", re.MULTILINE)


def clean_bidi(text):
    """For display only: text without the characters that reverse its direction, and without
    LRM at the start of a line. The stored text keeps them."""
    return _LINE_START_LRM.sub("", strip_direction_controls(text)[0])


DEFAULT_DAILY_LIMIT = 10


def _daily_limit(text):
    """Analyses per day (API calls). Unset or blank: the default. Anything but a whole number from 0 up stops the start."""
    if text is None or not text.strip():
        return DEFAULT_DAILY_LIMIT
    try:
        limit = int(text.strip())
    except ValueError:
        limit = -1
    if limit < 0:
        raise RuntimeError("ANALYSIS_DAILY_LIMIT must be a whole number, 0 or more")
    return limit


def _our_side(text):
    """The names in OUR_SIDE (comma-separated), without blanks and repeats."""
    names = []
    for name in text.split(","):
        name = name.strip()
        if name and name not in names:
            names.append(name)
    return names


def create_app(database_url=None):
    load_dotenv()  # reads .env if present; variables already set are not overridden

    app = Flask(__name__)
    app.logger.setLevel(logging.INFO)  # so that "analysis saved" is logged, as failures are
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
    app.config["ANALYSIS_DAILY_LIMIT"] = _daily_limit(os.environ.get("ANALYSIS_DAILY_LIMIT"))
    app.config["OUR_SIDE"] = _our_side(os.environ.get("OUR_SIDE", ""))
    csrf.init_app(app)
    app.after_request(add_security_headers)
    app.add_template_filter(clean_bidi)
    app.add_template_filter(format_display_date, "he_date")

    from app.web.routes import bp

    app.register_blueprint(bp)
    return app
