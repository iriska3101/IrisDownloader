"""Keep a temporary test service idle until its owner activates it."""
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer


class StandbyHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"Standby; Telegram bot is not running.\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


if __name__ == "__main__":
    if os.environ.get("BOT_PROBE_ENABLED") == "1" and os.environ.get("BOT_TOKEN"):
        os.execv(sys.executable, [sys.executable, "bot.py"])
    else:
        print("PROBE SERVICE: standby, bot inactive", flush=True)
        HTTPServer(("0.0.0.0", int(os.environ.get("PORT", "10000"))), StandbyHandler).serve_forever()
