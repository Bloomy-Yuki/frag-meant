# frag:8736f986
"""HTTP API: create links, follow them, read their stats."""

import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .codes import is_valid_url
from .store import LinkStore

# frag:bd7d0557
log = logging.getLogger("shortener")
store = LinkStore()


# frag:8b390c02
class ShortenerHandler(BaseHTTPRequestHandler):
    """Routes requests to the link store."""

    server_version = "shortener/0.3"

    # frag:c1560049
    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # frag:71079df9
    def do_POST(self) -> None:
        if self.path != "/links":
            self._send_json(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length", 0))
        data = json.loads(self.rfile.read(length))
        url = data.get("url", "")
        if not is_valid_url(url):
            self._send_json(400, {"error": "invalid url"})
            return
        link = store.create(url)
        log.info("created %s -> %s", link.code, link.url)
        self._send_json(201, {"code": link.code, "url": link.url})

    # frag:581d7891
    def do_GET(self) -> None:
        if self.path.startswith("/stats/"):
            link = store.stats(self.path[len("/stats/"):])
            if link is None:
                self._send_json(404, {"error": "unknown code"})
            else:
                self._send_json(200, link.__dict__)
            return
        target = store.resolve(self.path.lstrip("/"))
        if target is None:
            self._send_json(404, {"error": "unknown code"})
            return
        self.send_response(302)
        self.send_header("Location", target)
        self.end_headers()

    # frag:dd8d121d
    def do_DELETE(self) -> None:
        removed = store.delete(self.path.lstrip("/"))
        self._send_json(200 if removed else 404, {"deleted": removed})


# frag:5e7a9224
def run(host: str = "127.0.0.1", port: int = 8000) -> None:
    """Serve the API until interrupted."""
    logging.basicConfig(level=logging.INFO)
    server = ThreadingHTTPServer((host, port), ShortenerHandler)
    log.info("listening on http://%s:%d", host, port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


# frag:1c3a8083
if __name__ == "__main__":
    run()
