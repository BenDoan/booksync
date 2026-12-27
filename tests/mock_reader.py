"""In-memory CrossInk fixture with loopback HTTP, UDP and WebSocket sockets."""

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import PurePosixPath
from urllib.parse import parse_qs, urlsplit

from websockets.exceptions import ConnectionClosed
from websockets.sync.server import serve

from booksync.crossink import CrossInk

HOST = "127.0.0.1"


class MockReader:
    def __init__(self, mode="File Transfer", http_port=0, ws_port=0, model="X4 Pro"):
        self.model = model
        self.mode = mode
        self.files = {}
        self.uploads = []
        self.downloads = []
        self.deletions = []
        self.keep_deleted = False
        self.hashes = {}
        self.drop = False
        self.pause = None
        self.fail_scan = False
        self.bad_size = False
        self.ws = serve(self.handle, HOST, ws_port)
        self.port = self.ws.socket.getsockname()[1]
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.bind((HOST, 0))
        self.udp.settimeout(0.25)
        self.alive = True
        reader = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def respond(self, data, status=200):
                if not isinstance(data, bytes):
                    data = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                url = urlsplit(self.path)
                path = parse_qs(url.query).get("path", ["/"])[0]
                if url.path == "/api/status":
                    self.respond(
                        dict(
                            device=reader.model,
                            version="2.1.0" if reader.model == "X3" else "1.5.1-x4-pro",
                            serial="Not found",
                            mode="STA",
                            activity=reader.mode,
                        )
                    )
                elif url.path == "/api/files":
                    if reader.fail_scan:
                        self.send_error(500)
                        return
                    self.respond(
                        [
                            dict(
                                name=PurePosixPath(p).name,
                                sha256=reader.hashes.get(p),
                                isDirectory=v is None,
                                size=0 if v is None else len(v) + reader.bad_size,
                            )
                            for p, v in reader.files.copy().items()
                            if str(PurePosixPath(p).parent) == path
                        ]
                    )
                elif url.path == "/download":
                    reader.downloads.append(path)
                    self.respond(reader.files[path])
                else:
                    self.send_error(404)

            def do_POST(self):
                if self.path == "/delete":
                    fields = parse_qs(
                        self.rfile.read(int(self.headers["Content-Length"])).decode()
                    )
                    path = fields["path"][0]
                    if reader.files.get(path) is None:
                        self.send_error(404)
                        return
                    reader.deletions.append(path)
                    if not reader.keep_deleted:
                        del reader.files[path]
                        reader.hashes.pop(path, None)
                    self.respond(b"All items deleted successfully")
                    return
                if self.path != "/mkdir":
                    self.send_error(405)
                    return
                fields = parse_qs(
                    self.rfile.read(int(self.headers["Content-Length"])).decode()
                )
                folder = str(PurePosixPath(fields["path"][0]) / fields["name"][0])
                if any(p.casefold() == folder.casefold() for p in reader.files):
                    self.respond(b"Folder already exists", 400)
                    return
                if fields["name"][0] == "book":
                    self.respond(b"Invalid folder name", 400)
                    return
                reader.files[folder] = None
                self.respond({})

        self.http = ThreadingHTTPServer((HOST, http_port), Handler)

        # Keep shutdown from waiting for the default half-second HTTP poll.
        def serve_http():
            self.http.serve_forever(poll_interval=0.02)

        for target in (self.ws.serve_forever, serve_http, self.discover):
            threading.Thread(target=target, daemon=True).start()

    def discover(self):
        while self.alive:
            try:
                msg, addr = self.udp.recvfrom(512)
                if msg == b"hello":
                    self.udp.sendto(
                        f"crosspoint (on crosspoint);{self.port}".encode(), addr
                    )
            except TimeoutError:
                continue
            except OSError:
                return

    def handle(self, ws):
        start, name, n, folder = ws.recv().split(":")
        assert start == "START"
        path = str(PurePosixPath(folder) / name)
        if path in self.files:
            ws.send("ERROR:File already exists: " + name)
            return
        ws.send("READY")
        buf = bytearray()
        last = 0
        while len(buf) < int(n):
            try:
                buf.extend(ws.recv())
            except ConnectionClosed:
                # A staged upload disappears when the sender cancels.
                return
            if self.drop == "mid":
                ws.close()
                return
            if len(buf) - last >= 65536 or len(buf) == int(n):
                last = len(buf)
                ws.send(f"PROGRESS:{last}:{n}")
        self.files[path] = bytes(buf)
        self.uploads.append(path)
        if self.pause:
            self.pause.wait(12)
        if not self.drop:
            try:
                ws.send("DONE")
            except ConnectionClosed:
                if not self.pause:
                    raise

    def client(self, host=HOST, port=None):
        return CrossInk(host, self.port, self.http.server_port)

    def close(self):
        self.alive = False
        self.udp.close()
        self.ws.shutdown()
        self.http.shutdown()
        self.http.server_close()
