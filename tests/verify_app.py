"""
Automated end-to-end verification suite for Quote Generator with History.

Runs the Flask app as a subprocess against a temporary SQLite database and a
local fake quote API server on non-5000 test ports. Cleans up all processes
and temporary files in a finally block even if any assertion fails.
"""

import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests

ROOT_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
APP_PATH = os.path.join(ROOT_DIR, "backend", "app.py")


def is_port_free(port):
    """Return True if 127.0.0.1:<port> is not currently listening."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) != 0


def find_free_port(preferred):
    """Verify preferred port is free, otherwise pick an ephemeral free port."""
    if is_port_free(preferred):
        return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class FakeQuoteAPIState:
    """Thread-safe controller for the fake quote API responses."""

    def __init__(self):
        self.lock = threading.Lock()
        self.mode = "quote"
        self.current_quote = {
            "id": 1,
            "quote": "Simplicity is the soul of efficiency.",
            "author": "Austin Freeman",
        }
        self.sequence = []

    def set_quote(self, text, author, qid=1):
        with self.lock:
            self.mode = "quote"
            self.sequence = []
            self.current_quote = {"id": qid, "quote": text, "author": author}

    def set_sequence(self, items):
        """Set a list of (mode_or_dict) items popped one per request."""
        with self.lock:
            self.mode = "sequence"
            self.sequence = list(items)

    def set_mode(self, mode):
        with self.lock:
            self.mode = mode
            self.sequence = []


def make_fake_handler(state):
    class FakeQuoteHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            # Silence HTTP server logs during test output
            return

        def do_GET(self):
            with state.lock:
                mode = state.mode
                quote_payload = dict(state.current_quote)
                seq_item = state.sequence.pop(0) if (mode == "sequence" and state.sequence) else None

            if seq_item is not None:
                if isinstance(seq_item, dict):
                    body = json.dumps(seq_item).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                mode = seq_item

            if mode == "quote":
                body = json.dumps(quote_payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
            elif mode == "http_500":
                self.send_response(500)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(b"Internal Server Error")
            elif mode == "invalid_json":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b"{not-valid-json")
            elif mode == "missing_quote":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"id": 99, "author": "Nobody"}).encode("utf-8"))
            elif mode == "slow":
                time.sleep(1.5)
                body = json.dumps(quote_payload).encode("utf-8")
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                    pass
            else:
                self.send_response(500)
                self.end_headers()

    return FakeQuoteHandler


def start_flask_app(app_port, db_path, api_url, timeout_sec="0.5"):
    """Launch backend/app.py as a subprocess and wait until it responds."""
    env = os.environ.copy()
    env["PORT"] = str(app_port)
    env["QUOTE_DB_PATH"] = db_path
    env["QUOTE_API_URL"] = api_url
    env["QUOTE_TIMEOUT"] = str(timeout_sec)

    proc = subprocess.Popen(
        [sys.executable, APP_PATH],
        cwd=ROOT_DIR,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    base_url = f"http://127.0.0.1:{app_port}"
    deadline = time.time() + 10.0
    while time.time() < deadline:
        if proc.poll() is not None:
            stdout, stderr = proc.communicate()
            raise RuntimeError(
                f"Flask exited early (code {proc.returncode}).\nSTDOUT:\n{stdout}\nSTDERR:\n{stderr}"
            )
        try:
            r = requests.get(f"{base_url}/api/history", timeout=0.5)
            if r.status_code == 200:
                return proc
        except requests.RequestException:
            pass
        time.sleep(0.15)

    proc.terminate()
    raise RuntimeError("Flask server did not become ready within 10 seconds.")


def stop_process(proc):
    """Gracefully stop a subprocess if it is still running."""
    if proc is None:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)


def assert_json_error(response, expected_statuses):
    """Verify response has expected status, valid JSON with error+message, and no HTML."""
    assert response.status_code in expected_statuses, (
        f"Expected status in {expected_statuses}, got {response.status_code}: {response.text}"
    )
    ctype = response.headers.get("Content-Type", "")
    assert "application/json" in ctype, f"Expected JSON content-type, got {ctype}"
    assert "<html" not in response.text.lower(), "Error response must not contain HTML"
    data = response.json()
    assert isinstance(data, dict), "Error JSON must be an object"
    assert data.get("error"), f"Missing 'error' code in {data}"
    assert data.get("message"), f"Missing 'message' in {data}"
    return data


def run_tests():
    # Ensure test ports are free before starting
    app_port = find_free_port(5051)
    fake_api_port = find_free_port(5052)
    assert app_port != 5000 and fake_api_port != 5000, "Tests must not use port 5000"
    assert app_port != fake_api_port

    temp_dir = tempfile.mkdtemp(prefix="quote_verify_")
    db_path = os.path.join(temp_dir, "test_quotes.db")
    fake_api_url = f"http://127.0.0.1:{fake_api_port}/quotes/random"
    base_url = f"http://127.0.0.1:{app_port}"

    state = FakeQuoteAPIState()
    fake_server = ThreadingHTTPServer(("127.0.0.1", fake_api_port), make_fake_handler(state))
    fake_thread = threading.Thread(target=fake_server.serve_forever, daemon=True)
    fake_thread.start()

    flask_proc = None
    passed = 0

    def check(name, fn):
        nonlocal passed
        fn()
        passed += 1
        print(f"PASS: {name}")

    try:
        flask_proc = start_flask_app(app_port, db_path, fake_api_url, timeout_sec="0.5")

        # 1. Static frontend assets load
        def test_frontend_assets():
            r_html = requests.get(f"{base_url}/", timeout=2)
            assert r_html.status_code == 200
            assert "Quote Archive" in r_html.text
            assert 'rel="icon"' in r_html.text

            r_css = requests.get(f"{base_url}/style.css", timeout=2)
            assert r_css.status_code == 200
            assert "--bg:" in r_css.text

            r_js = requests.get(f"{base_url}/script.js", timeout=2)
            assert r_js.status_code == 200
            assert "textContent" in r_js.text

        check("Frontend assets (/, /style.css, /script.js) load", test_frontend_assets)

        # 2. DB created automatically & initial history empty
        def test_db_created_and_empty():
            assert os.path.exists(db_path), "SQLite DB should be created automatically"
            r = requests.get(f"{base_url}/api/history", timeout=2)
            assert r.status_code == 200
            data = r.json()
            assert data["history"] == []
            assert data["total_count"] == 0

        check("Database auto-created and initial history is empty", test_db_created_and_empty)

        # 3. POST saves a quote & GET /api/history returns it
        def test_post_saves_and_history_returns():
            state.set_quote("Simplicity is the soul of efficiency.", "Austin Freeman", 1)
            r = requests.post(f"{base_url}/api/quotes/new", timeout=2)
            assert r.status_code == 200
            data = r.json()
            assert data["duplicate"] is False
            q = data["quote"]
            assert q["text"] == "Simplicity is the soul of efficiency."
            assert q["author"] == "Austin Freeman"
            assert q["fetched_at"].endswith("Z")
            assert data["total_count"] == 1
            assert len(data["history"]) == 1

            hist = requests.get(f"{base_url}/api/history", timeout=2).json()
            assert hist["total_count"] == 1
            assert hist["history"][0]["text"] == q["text"]

        check("POST /api/quotes/new saves quote and GET /api/history returns it", test_post_saves_and_history_returns)

        # 4. Duplicate protection & retry logic
        def test_duplicate_protection_and_retry():
            # Same quote with extra whitespace/casing should still be deduplicated
            state.set_quote("  Simplicity   is the soul of efficiency. ", "austin freeman", 1)
            r_dup = requests.post(f"{base_url}/api/quotes/new", timeout=2)
            assert r_dup.status_code == 200
            d_dup = r_dup.json()
            assert d_dup["duplicate"] is True
            assert d_dup["total_count"] == 1

            # Verify exactly 1 row in SQLite
            conn = sqlite3.connect(db_path)
            count = conn.execute("SELECT COUNT(*) FROM history").fetchone()[0]
            conn.close()
            assert count == 1, f"Expected 1 row in DB, found {count}"

            # Retry logic: 1st attempt returns known quote, 2nd returns a new quote
            state.set_sequence([
                {"id": 1, "quote": "Simplicity is the soul of efficiency.", "author": "Austin Freeman"},
                {"id": 2, "quote": "Make it work, make it right, make it fast.", "author": "Kent Beck"},
            ])
            r_retry = requests.post(f"{base_url}/api/quotes/new", timeout=2)
            assert r_retry.status_code == 200
            d_retry = r_retry.json()
            assert d_retry["duplicate"] is False
            assert d_retry["quote"]["author"] == "Kent Beck"
            assert d_retry["total_count"] == 2

        check("Duplicate protection (1 row) and retry finds new quote", test_duplicate_protection_and_retry)

        # 5. All 5 failure modes return friendly JSON and keep server alive
        def test_failure_modes():
            for mode, expected_codes in [
                ("http_500", (502,)),
                ("invalid_json", (502,)),
                ("missing_quote", (502,)),
                ("slow", (504,)),
            ]:
                state.set_mode(mode)
                r = requests.post(f"{base_url}/api/quotes/new", timeout=5)
                assert_json_error(r, expected_codes)
                # Server still answers history afterwards
                r_hist = requests.get(f"{base_url}/api/history", timeout=2)
                assert r_hist.status_code == 200
                assert r_hist.json()["total_count"] == 2

            # 5th mode: unreachable API (use 2.5s timeout so Windows TCP RST completes -> 502)
            dead_port = find_free_port(5059)
            stop_process(flask_proc)
            flask_proc_dead = start_flask_app(
                app_port, db_path, f"http://127.0.0.1:{dead_port}/quotes/random", timeout_sec="2.5"
            )
            try:
                r_unreach = requests.post(f"{base_url}/api/quotes/new", timeout=5)
                assert_json_error(r_unreach, (502,))
                r_hist = requests.get(f"{base_url}/api/history", timeout=2)
                assert r_hist.status_code == 200
            finally:
                stop_process(flask_proc_dead)

        check("All 5 API failure modes return friendly JSON without crashing", test_failure_modes)

        # Restart Flask pointing back to the working fake API for remaining tests
        flask_proc = start_flask_app(app_port, db_path, fake_api_url, timeout_sec="0.5")

        # 6. History limited to 10 newest first
        def test_history_limit_and_order():
            for i in range(3, 13):
                state.set_quote(f"Unique test quote number {i}", f"Author {i}", i)
                r = requests.post(f"{base_url}/api/quotes/new", timeout=2)
                assert r.status_code == 200
                assert r.json()["duplicate"] is False

            hist = requests.get(f"{base_url}/api/history", timeout=2).json()
            assert hist["total_count"] == 12
            assert len(hist["history"]) == 10
            assert hist["history"][0]["text"] == "Unique test quote number 12"
            assert hist["history"][-1]["text"] == "Unique test quote number 3"

        check("History limited to 10 items, newest first", test_history_limit_and_order)

        # 7. Unknown /api route returns JSON 404 & wrong method returns JSON 405
        def test_api_json_404_and_405():
            r_404 = requests.get(f"{base_url}/api/does-not-exist", timeout=2)
            assert_json_error(r_404, (404,))

            r_405 = requests.get(f"{base_url}/api/quotes/new", timeout=2)
            assert_json_error(r_405, (405,))

        check("Unknown /api route returns JSON 404 and wrong method returns JSON 405", test_api_json_404_and_405)

        # 8. Restart persistence test
        def test_restart_persistence():
            stop_process(flask_proc)
            restarted_proc = start_flask_app(app_port, db_path, fake_api_url, timeout_sec="0.5")
            try:
                hist = requests.get(f"{base_url}/api/history", timeout=2).json()
                assert hist["total_count"] == 12
                assert len(hist["history"]) == 10
                assert hist["history"][0]["text"] == "Unique test quote number 12"
            finally:
                stop_process(restarted_proc)

        check("History persists across server restart", test_restart_persistence)
        flask_proc = None

        print(f"\nALL {passed} AUTOMATED TESTS PASSED.")
    finally:
        stop_process(flask_proc)
        fake_server.shutdown()
        fake_server.server_close()
        shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_tests()
