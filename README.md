# Quote Generator with History

A full stack web application that fetches random quotes from an external API through a Flask backend, displays them in a minimalist interface, and persists a deduplicated history in SQLite.

## Features

- **Backend API Integration**: Fetches random quotes from `https://dummyjson.com/quotes/random` via Python `requests` with a configurable timeout (never directly from the browser).
- **Persistent SQLite History**: Automatically creates `backend/quotes.db` on first run and stores every quote (`text`, `author`, `fetched_at`) so history survives server restarts.
- **Duplicate Protection**: Prevents saving the same quote twice using a canonical `quote_key` (`UNIQUE` constraint) and `INSERT OR IGNORE`, plus up to 3 fetch attempts to find a fresh quote.
- **Graceful Failure Handling**: Returns structured JSON errors (`502` / `504`) on timeouts, network errors, or invalid upstream payloads, keeping the UI functional with an inline retry banner.
- **Rich Minimalist UI**: "Ink & Coral" light and dark themes (remembered in `localStorage`), responsive layout, keyboard navigation, `aria-live` announcements, and one-click quote copying.
- **XSS-Safe Rendering**: All external quote text and authors are inserted strictly via `textContent`.

## Tech Stack

- **Frontend**: Plain HTML, CSS, and vanilla JavaScript (no frameworks, no build step)
- **Backend**: Python, Flask (`3.1.3`), Requests (`2.34.2`)
- **Database**: SQLite (`quotes.db`, created automatically)

## Screenshots

### Light Theme
![Quote Generator Light Theme](screenshots/home.png)

### Dark Theme
![Quote Generator Dark Theme](screenshots/dark.png)

## Project Structure

```text
quote-generator-history/
  backend/
    app.py
    requirements.txt
  frontend/
    index.html
    style.css
    script.js
  tests/
    verify_app.py
  screenshots/
    .gitkeep
    home.png
    dark.png
  .gitignore
  README.md
```

## Windows Setup & Run

1. Open PowerShell in the project root folder (`quote-generator-history`):

   ```powershell
   python -m venv venv
   .\venv\Scripts\Activate.ps1
   pip install -r backend\requirements.txt
   ```

2. Start the application (Flask serves both the API and the frontend):

   ```powershell
   python backend\app.py
   ```

3. Open your browser to:

   ```text
   http://127.0.0.1:5000
   ```

## API Endpoints

| Method | Endpoint | Description | Success Status |
| --- | --- | --- | --- |
| `GET` | `/` | Serves the single-page frontend (`index.html`) | `200` |
| `GET` | `/api/history` | Returns the last 10 saved quotes (newest first) and `total_count` | `200` |
| `POST` | `/api/quotes/new` | Fetches a random quote from the external API, saves it if new, and returns `{ quote, duplicate, history, total_count }` | `200` |

All `/api/*` errors (including `404` and `405`) return JSON `{ "error": "...", "message": "..." }` instead of HTML error pages.

## How Duplicates Are Prevented

- Before inserting, the backend builds a canonical `quote_key` by trimming whitespace, collapsing internal spaces, and lowercasing `"{text}|{author}"`.
- The `history` table enforces `quote_key TEXT NOT NULL UNIQUE`, and inserts use `INSERT OR IGNORE`.
- Even under concurrent requests, SQLite guarantees a quote is never stored twice and its original `fetched_at` timestamp is preserved.
- `POST /api/quotes/new` retries up to 3 times if the upstream API returns an already-saved quote; if all attempts are known, it returns the existing quote with `"duplicate": true`.

## How API Failures Are Handled

- Every outgoing `requests.get()` call uses `timeout=QUOTE_TIMEOUT` (default `5` seconds) inside a `try/except` block handling `Timeout`, `ConnectionError`, `RequestException`, non-200 status codes, invalid JSON, and missing/empty fields.
- On failure, Flask logs the technical details using Python's `logging` module and returns HTTP `502` or `504` with a friendly JSON message.
- The frontend displays an inline warning banner with a **Try again** button while keeping the previous quote and saved history visible.

## Simulating an API Failure

Set `QUOTE_API_URL` to an unreachable address (and optionally shorten `QUOTE_TIMEOUT`) before starting the server:

```powershell
$env:QUOTE_API_URL = "http://127.0.0.1:9/nothing"
$env:QUOTE_TIMEOUT = "1"
python backend\app.py
```

Click **New quote** in the browser to see the friendly inline error banner while existing history remains intact. Reset the environment variables (or open a new shell) and restart to restore normal operation.

## Running Automated Tests

The test suite uses a temporary SQLite database and a local fake quote API on non-5000 ports, then cleans up automatically:

```powershell
python tests\verify_app.py
```

---

Built by Tharak Prabhu as Task 4 of the Virtual Works Full Stack Web Developer internship.
