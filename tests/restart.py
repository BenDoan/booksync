"""Optional loopback process integration check. Requires free unprivileged ports 80 and 81."""

import os
import subprocess
import tempfile
import threading
import time

import httpx

from .mock_reader import MockReader
from .test_booksync import fixture


def until(fn):
    for _ in range(250):
        try:
            if fn():
                return
        except httpx.ConnectError:
            pass
        time.sleep(0.1)
    raise AssertionError("Operation timed out")


def main():
    reader = MockReader(http_port=80, ws_port=81)
    reader.pause = threading.Event()
    process = None
    with (
        tempfile.TemporaryDirectory() as root,
        httpx.Client(base_url="http://127.0.0.1:18119/api/", trust_env=False) as c,
    ):

        def launch():
            nonlocal process
            process = subprocess.Popen(
                ["./run"],
                env={
                    **os.environ,
                    "BOOKSYNC_DATA": root,
                    "BOOKSYNC_HOST": "127.0.0.1",
                    "BOOKSYNC_PORT": "18119",
                },
            )
            until(lambda: c.get("health").is_success)

        def ready():
            return c.get("device").json()["phase"] == "Ready"

        try:
            launch()
            for name in ["One", "Two", "Three"]:
                c.post(
                    "books", files={"file": (name + ".epub", fixture(name))}
                ).raise_for_status()
            c.post("device/scan", json={"host": "127.0.0.1"}).raise_for_status()
            until(ready)
            c.post("device/send", json={}).raise_for_status()
            until(lambda: len(reader.uploads) == 1)
            process.terminate()
            process.wait(15)
            reader.pause.set()
            launch()
            until(lambda: len(reader.uploads) == 3 and ready())
            groups = c.get("preview").json()["groups"]
            assert len(groups["unchanged"]) == 3 and not groups["missing"]
            assert len(set(reader.uploads)) == 3
            print("Restart recovered three uploads with no duplicate writes")
        finally:
            reader.pause.set()
            if process and process.poll() is None:
                process.terminate()
                process.wait(15)
            reader.close()


if __name__ == "__main__":
    main()
