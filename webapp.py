"""Read-only Mini App HTTP service. Deploy behind an HTTPS reverse proxy."""
import json
import logging
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

from bronline import snapshot

ROOT = Path(__file__).with_name('docs')
LOG = logging.getLogger('webapp')
STATIC = {'/': ('index.html', 'text/html; charset=utf-8'),
          '/index.html': ('index.html', 'text/html; charset=utf-8'),
          '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
          '/style.css': ('style.css', 'text/css; charset=utf-8'),
          '/config.js': ('config.js', 'text/javascript; charset=utf-8')}


class Handler(BaseHTTPRequestHandler):
    def send_data(self, code, body, content_type, api=False):
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store' if api else 'no-cache')
        self.send_header('X-Content-Type-Options', 'nosniff')
        # Public, read-only data, no credentials. Restrict cross-origin requests
        # to the configured GitHub Pages origin.
        if api and self.headers.get('Origin') == 'https://blackhubadmin-pixel.github.io':
            self.send_header('Access-Control-Allow-Origin', 'https://blackhubadmin-pixel.github.io')
            self.send_header('Vary', 'Origin')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == '/api/servers':
            try:
                data = {k:v for k,v in snapshot().items() if k != 'report'}
                self.send_data(200, json.dumps(data, ensure_ascii=False).encode(), 'application/json; charset=utf-8', True)
            except Exception:
                LOG.exception('Snapshot unavailable')
                self.send_data(503, b'{"error":"unavailable"}', 'application/json', True)
        elif path == '/health':
            self.send_data(200, b'{"ok":true}', 'application/json', True)
        elif path in STATIC:
            name, mime = STATIC[path]
            self.send_data(200, (ROOT / name).read_bytes(), mime)
        else:
            self.send_data(404, b'Not found', 'text/plain')

    def log_message(self, fmt, *args):
        LOG.debug(fmt, *args)


class Server(HTTPServer):
    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(10)
        return sock, addr


def start_web():
    port = int(os.getenv('PORT', '8000'))
    server = Server(('0.0.0.0', port), Handler)
    Thread(target=server.serve_forever, daemon=True, name='miniapp').start()
    LOG.info('Mini App HTTP listening on port %s', port)
    return server


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    Server(('0.0.0.0', int(os.getenv('PORT', '8000'))), Handler).serve_forever()
