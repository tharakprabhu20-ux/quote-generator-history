"""
Quote Generator with History - Flask Backend

Flow:
  Browser click -> POST /api/quotes/new -> Flask calls external API via
  requests.get(QUOTE_API_URL, timeout=QUOTE_TIMEOUT) -> validate & clean ->
  INSERT OR IGNORE into SQLite history table -> return JSON -> UI updates.
"""

import logging
import os
import sqlite3
from datetime import datetime, timezone

import requests
from flask import Flask, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException

# ---------------------------------------------------------------------------
# Configuration (overridable via environment variables for testing & deploy)
# ---------------------------------------------------------------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIR = os.path.normpath(os.path.join(BASE_DIR, "..", "frontend"))

QUOTE_API_URL = os.environ.get(
    "QUOTE_API_URL", "https://dummyjson.com/quotes/random"
)
QUOTE_DB_PATH = os.environ.get(
    "QUOTE_DB_PATH", os.path.join(BASE_DIR, "quotes.db")
)
QUOTE_TIMEOUT = float(os.environ.get("QUOTE_TIMEOUT", "5"))
PORT = int(os.environ.get("PORT", "5000"))

MAX_TEXT_LENGTH = 1000
MAX_AUTHOR_LENGTH = 200
MAX_FETCH_ATTEMPTS = 3
HISTORY_LIMIT = 10
USER_AGENT = "QuoteGeneratorWithHistory/1.0 (Flask; Python)"

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("quote_app")

app = Flask(__name__)


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------
def get_db_connection():
    """Open a new SQLite connection with a short timeout and row_factory."""
    db_dir = os.path.dirname(os.path.abspath(QUOTE_DB_PATH))
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    conn = sqlite3.connect(QUOTE_DB_PATH, timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Create the history table on first run if it does not exist."""
    conn = get_db_connection()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT NOT NULL,
                author TEXT NOT NULL,
                quote_key TEXT NOT NULL UNIQUE,
                fetched_at TEXT NOT NULL
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def normalize_quote_key(text, author):
    """Build a canonical deduplication key: lowercase with collapsed spaces."""
    norm_text = " ".join(text.split()).lower()
    norm_author = " ".join(author.split()).lower()
    return f"{norm_text}|{norm_author}"


def row_to_dict(row):
    """Convert a sqlite3.Row from history into a JSON-serializable dict."""
    return {
        "id": row["id"],
        "text": row["text"],
        "author": row["author"],
        "fetched_at": row["fetched_at"],
    }


def fetch_history_snapshot(conn):
    """Return (last_10_quotes_newest_first, total_count) from SQLite."""
    rows = conn.execute(
        """
        SELECT id, text, author, fetched_at
        FROM history
        ORDER BY id DESC
        LIMIT ?
        """,
        (HISTORY_LIMIT,),
    ).fetchall()
    total_row = conn.execute("SELECT COUNT(*) AS cnt FROM history").fetchone()
    total_count = total_row["cnt"] if total_row else 0
    return [row_to_dict(r) for r in rows], total_count


# ---------------------------------------------------------------------------
# External API helper
# ---------------------------------------------------------------------------
class UpstreamQuoteError(Exception):
    """Structured error raised when the external quote API fails."""

    def __init__(self, status_code, error_code, message):
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.message = message


def fetch_external_quote():
    """
    Call QUOTE_API_URL from the backend with a timeout and validate payload.
    Returns (cleaned_text, cleaned_author) or raises UpstreamQuoteError.
    """
    try:
        response = requests.get(
            QUOTE_API_URL,
            timeout=QUOTE_TIMEOUT,
            headers={"User-Agent": USER_AGENT},
        )
    except requests.exceptions.Timeout as exc:
        logger.warning("Quote API request timed out after %ss: %s", QUOTE_TIMEOUT, exc)
        raise UpstreamQuoteError(
            504,
            "upstream_timeout",
            "The quote service took too long to respond. Please try again in a moment.",
        ) from exc
    except requests.exceptions.ConnectionError as exc:
        logger.warning("Could not connect to quote API: %s", exc)
        raise UpstreamQuoteError(
            502,
            "upstream_unreachable",
            "We could not reach the quote service right now. Please try again in a moment.",
        ) from exc
    except requests.exceptions.RequestException as exc:
        logger.warning("Quote API request failed: %s", exc)
        raise UpstreamQuoteError(
            502,
            "upstream_request_failed",
            "We could not reach the quote service right now. Please try again in a moment.",
        ) from exc

    if response.status_code != 200:
        logger.warning("Quote API returned HTTP %s", response.status_code)
        raise UpstreamQuoteError(
            502,
            "upstream_bad_status",
            "The quote service returned an unexpected error. Please try again in a moment.",
        )

    try:
        payload = response.json()
    except ValueError as exc:
        logger.warning("Quote API returned invalid JSON: %s", exc)
        raise UpstreamQuoteError(
            502,
            "upstream_invalid_json",
            "The quote service sent an unreadable response. Please try again in a moment.",
        ) from exc

    if not isinstance(payload, dict):
        logger.warning("Quote API JSON payload was not an object")
        raise UpstreamQuoteError(
            502,
            "upstream_invalid_payload",
            "The quote service sent an unexpected response format. Please try again in a moment.",
        )

    raw_text = payload.get("quote")
    raw_author = payload.get("author")

    if not isinstance(raw_text, str) or not isinstance(raw_author, str):
        logger.warning("Quote API payload missing string 'quote' or 'author' fields")
        raise UpstreamQuoteError(
            502,
            "upstream_missing_fields",
            "The quote service returned an incomplete quote. Please try again in a moment.",
        )

    cleaned_text = raw_text.strip()[:MAX_TEXT_LENGTH].strip()
    cleaned_author = raw_author.strip()[:MAX_AUTHOR_LENGTH].strip()

    if not cleaned_text or not cleaned_author:
        logger.warning("Quote API payload had empty 'quote' or 'author' after trimming")
        raise UpstreamQuoteError(
            502,
            "upstream_empty_fields",
            "The quote service returned an empty quote. Please try again in a moment.",
        )

    return cleaned_text, cleaned_author


# ---------------------------------------------------------------------------
# Frontend routes
# ---------------------------------------------------------------------------
@app.route("/")
def serve_index():
    """Serve the single-page frontend."""
    return send_from_directory(FRONTEND_DIR, "index.html")


@app.route("/style.css")
def serve_css():
    """Serve the stylesheet."""
    return send_from_directory(FRONTEND_DIR, "style.css")


@app.route("/script.js")
def serve_js():
    """Serve the client-side JavaScript."""
    return send_from_directory(FRONTEND_DIR, "script.js")


# ---------------------------------------------------------------------------
# API routes
# ---------------------------------------------------------------------------
@app.route("/api/history", methods=["GET"])
def get_history():
    """Return the last 10 saved quotes (newest first) and total saved count."""
    init_db()
    conn = get_db_connection()
    try:
        history, total_count = fetch_history_snapshot(conn)
        return jsonify({"history": history, "total_count": total_count}), 200
    finally:
        conn.close()


@app.route("/api/quotes/new", methods=["POST"])
def create_new_quote():
    """
    Fetch a random quote from the configured external API and save it in SQLite.
    Retries up to MAX_FETCH_ATTEMPTS times if the API returns an already-saved quote.
    """
    init_db()

    saved_quote = None
    is_duplicate = False
    last_duplicate_key = None

    conn = get_db_connection()
    try:
        for attempt in range(1, MAX_FETCH_ATTEMPTS + 1):
            try:
                text, author = fetch_external_quote()
            except UpstreamQuoteError as exc:
                return (
                    jsonify({"error": exc.error_code, "message": exc.message}),
                    exc.status_code,
                )

            quote_key = normalize_quote_key(text, author)
            fetched_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO history (text, author, quote_key, fetched_at)
                VALUES (?, ?, ?, ?)
                """,
                (text, author, quote_key, fetched_at),
            )
            conn.commit()

            if cursor.rowcount == 1:
                row = conn.execute(
                    "SELECT id, text, author, fetched_at FROM history WHERE id = ?",
                    (cursor.lastrowid,),
                ).fetchone()
                saved_quote = row_to_dict(row)
                is_duplicate = False
                break

            logger.info(
                "Duplicate quote encountered on attempt %d/%d",
                attempt,
                MAX_FETCH_ATTEMPTS,
            )
            last_duplicate_key = quote_key

        if saved_quote is None and last_duplicate_key is not None:
            row = conn.execute(
                "SELECT id, text, author, fetched_at FROM history WHERE quote_key = ?",
                (last_duplicate_key,),
            ).fetchone()
            saved_quote = row_to_dict(row)
            is_duplicate = True

        history, total_count = fetch_history_snapshot(conn)
        return (
            jsonify(
                {
                    "quote": saved_quote,
                    "duplicate": is_duplicate,
                    "history": history,
                    "total_count": total_count,
                }
            ),
            200,
        )
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# JSON error handlers for all /api/* routes
# ---------------------------------------------------------------------------
@app.errorhandler(HTTPException)
def handle_http_exception(exc):
    """Ensure every /api/* HTTP error (404, 405, etc.) returns JSON, not HTML."""
    if request.path.startswith("/api/"):
        return (
            jsonify(
                {
                    "error": f"http_{exc.code}",
                    "message": exc.description or "Request error.",
                }
            ),
            exc.code,
        )
    return exc


@app.errorhandler(Exception)
def handle_unexpected_exception(exc):
    """Catch-all handler so /api/* never leaks an HTML traceback page."""
    logger.exception("Unhandled server error: %s", exc)
    if request.path.startswith("/api/"):
        return (
            jsonify(
                {
                    "error": "internal_error",
                    "message": "An unexpected server error occurred. Please try again.",
                }
            ),
            500,
        )
    return jsonify({"error": "internal_error", "message": "Unexpected error."}), 500


# Ensure database is initialized when module is loaded or run directly
init_db()

if __name__ == "__main__":
    logger.info("Starting Quote Generator server on http://127.0.0.1:%d", PORT)
    app.run(host="127.0.0.1", port=PORT, debug=False)
