import ipaddress
import re
import socket
from pathlib import PurePosixPath

import httpx
from websockets.sync.client import connect

from .epub import LIMIT


def address(host):
    ip = ipaddress.IPv4Address(host)
    if not any(
        ip in ipaddress.ip_network(net)
        for net in (
            "10.0.0.0/8",
            "192.168.0.0/16",
            "172.16.0.0/12",
            "127.0.0.0/8",
            "100.64.0.0/10",
        )
    ):
        raise ValueError("Enter a private IPv4 address")
    return str(ip)


def discover(target="255.255.255.255", port=8134):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(3)
        sock.sendto(b"hello", (target, port))
        try:
            reply, (host, _) = sock.recvfrom(512)
        except TimeoutError:
            raise ValueError(
                "No reader found. Open File Transfer or Calibre Wireless and enter its IP."
            )
        match = re.fullmatch(rb"crosspoint \(on .*\);(\d+)", reply.strip())
        if not match:
            raise ValueError("Unexpected discovery reply")
        return address(host), int(match[1])


class CrossInk:
    def __init__(self, host, port=81, http_port=80):
        self.hashes = {}
        self.host = address(host)
        self.ws = f"ws://{self.host}:{port}/"
        self.base = f"http://{self.host}:{http_port}"

    def get(self, endpoint, **params):
        return (
            httpx.get(self.base + endpoint, params=params, timeout=20, trust_env=False)
            .raise_for_status()
            .json()
        )

    def status(self):
        info = self.get("/api/status")
        serial = info.get("serial")
        key = serial if serial and serial != "Not found" else self.host
        # Some readers omit the serial and share a DHCP address at different times.
        model = info["device"].strip()
        if re.fullmatch(r"(?:Xteink[ -]*)?X3", model, re.IGNORECASE):
            model = "X3"
            key = "x3:" + key
        return {
            "host": self.host,
            "device": model,
            "version": info["version"],
            "key": key,
        }

    def files(self, path):
        items = self.get("/api/files", path=path)
        if not isinstance(items, list):
            raise ValueError("Incomplete directory")
        result = {}
        for item in items:
            name = item["name"]
            if (
                not name
                or "/" in name
                or "\\" in name
                or name in (".", "..")
                or name in result
            ):
                raise ValueError("Unsafe or duplicate path")
            if type(item["isDirectory"]) != bool or not isinstance(
                item.get("size", 0), int
            ):
                raise ValueError("Invalid file listing")
            sha = item.get("sha256") or item.get("hash")
            if isinstance(sha, str) and re.fullmatch("[a-fA-F0-9]{64}", sha):
                self.hashes[str(PurePosixPath(path) / name)] = sha.lower()
            result[name] = None if item["isDirectory"] else item["size"]
        return result

    def inventory(self, report=None):
        self.hashes.clear()
        stack = ["/"]
        books = 0
        paths = {}
        done = 0
        while stack:
            folder = stack.pop()
            if report:
                report(folder, done, done + 1 + len(stack), books)
            for name, size in self.files(folder).items():
                path = str(PurePosixPath(folder) / name)
                if len(path) > 1024 or len(paths) > 200000:
                    raise ValueError("Inventory too large")
                paths[path] = size
                if size is None:
                    stack.append(path)
                elif name.lower().endswith(".epub"):
                    books += 1
            done += 1
        return paths

    def delete_epub(self, path, size, sha):
        target = PurePosixPath(path)
        folder = str(target.parent)
        if (
            not path.startswith("/")
            or path.startswith("//")
            or str(target) != path
            or ".." in target.parts
            or "\\" in path
            or any(ord(ch) < 32 for ch in path)
            or target.suffix.lower() != ".epub"
        ):
            raise ValueError("Invalid reader EPUB path")
        listing = self.files(folder)
        current = self.hashes.get(path)
        if listing.get(target.name) != size or (sha and current and current != sha):
            raise ValueError("Reader file changed or missing. Scan again.")
        httpx.post(
            self.base + "/delete",
            data={"path": path},
            timeout=20,
            trust_env=False,
        ).raise_for_status()
        if target.name in self.files(folder):
            raise ValueError("File still present on reader. Scan again.")

    def download(self, path, size):
        if size > LIMIT:
            raise ValueError("Device file too large")
        buf = bytearray()
        with httpx.stream(
            "GET",
            self.base + "/download",
            params={"path": path},
            timeout=60,
            trust_env=False,
        ) as r:
            r.raise_for_status()
            for chunk in r.iter_bytes(65536):
                buf.extend(chunk)
                if len(buf) > size:
                    raise ValueError("File changed during download")
        if len(buf) != size:
            raise ValueError("Incomplete download")
        return bytes(buf)

    def mkdir(self, path, name):
        response = httpx.post(
            self.base + "/mkdir",
            data={"path": path, "name": name},
            trust_env=False,
            timeout=15,
        )
        if response.is_success:
            return name
        target = PurePosixPath(path) / name
        reason = " ".join(response.text.split())[:180]
        if response.status_code == 400 and reason == "Folder already exists":
            # A stale listing or a concurrent mkdir can race the initial scan.
            for entry, size in self.files(path).items():
                if entry.casefold() == name.casefold():
                    if size is None:
                        return entry
                    reason = "A file occupies the folder path"
                    break
            else:
                reason = "Folder already exists but is missing from the reader listing"
        raise ValueError(
            f"Could not create {target} on the reader (HTTP {response.status_code}). "
            f"{reason or response.reason_phrase}"
        )

    def upload(self, path, data, progress):
        dest = PurePosixPath(path)
        with connect(
            self.ws,
            proxy=None,
            compression=None,
            ping_interval=None,
            open_timeout=8,
            close_timeout=2,
        ) as ws:
            ws.send(f"START:{dest.name}:{len(data)}:{dest.parent}")
            reply = ws.recv(15)
            if reply != "READY":
                raise ValueError(str(reply))
            # Bound data in flight to one firmware acknowledgement window.
            sent = 0
            while sent < len(data):
                end = min(sent + 65536, len(data))
                while sent < end:
                    chunk = data[sent : min(end, sent + 4096)]
                    ws.send(chunk)
                    sent += len(chunk)
                while True:
                    msg = ws.recv(45)
                    if not msg.startswith("PROGRESS:"):
                        raise ValueError(str(msg))
                    _, count, total = msg.split(":")
                    progress(int(count), int(total))
                    if int(count) >= end:
                        break
            reply = ws.recv(45)
            if reply != "DONE":
                raise ValueError(str(reply))
        if self.files(str(dest.parent)).get(dest.name) != len(data):
            raise ValueError("Upload size mismatch")
