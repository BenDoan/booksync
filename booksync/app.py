import logging
import os
import re
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import genre_queue, metadata, sync
from . import store as s
from .epub import FIELDS, LIMIT, Book, isbn, mime
from .normalize import NORMALIZERS

log = logging.getLogger("booksync")
if os.getenv("BOOKSYNC_METADATA_DEBUG") == "1":
    logging.basicConfig()
    metadata.log.setLevel(logging.DEBUG)


def conversions(stop):
    while not stop.is_set():
        with s.db() as c:
            row = c.execute(
                "select ref from jobs where kind='convert' and status='queued' limit 1"
            ).fetchone()
            if row:
                c.execute(
                    "update jobs set status='running' where kind='convert' and ref=?",
                    (row[0],),
                )
        if not row:
            stop.wait(0.5)
            continue
        try:
            s.convert(row[0])
            with s.db() as c:
                c.execute(
                    "delete from jobs where kind='convert' and ref=? and status='running'",
                    (row[0],),
                )
        except Exception as exc:
            with s.db() as c:
                c.execute(
                    "update jobs set status='failed', error=? where kind='convert' and ref=? and status='running'",
                    (str(exc), row[0]),
                )


page_requests = threading.Event()


def page_worker(stop):
    while not stop.is_set():
        if page_requests.wait(0.5):
            page_requests.clear()
            try:
                s.index_pages(stop)
            except Exception:
                log.exception("Page indexing failed")


def metadata_worker(stop):
    while not stop.wait(0.3):
        try:
            genre_queue.tick()
        except Exception:
            log.exception("Genre lookup failed")
        try:
            metadata.tick()
        except Exception:
            log.exception("Metadata request failed")


def device_worker(stop):
    with s.db() as c:
        pending = c.execute(
            "select 1 from jobs where kind!='convert' and status='queued' limit 1"
        ).fetchone()
    if pending:
        sync.session("resume", stop=stop)
    while not stop.wait(6):
        if not sync.mutex.acquire(False):
            continue
        try:
            cfg = s.setting("reader")
            if not cfg:
                continue
            identity = sync.client().status()
            if identity["key"] != cfg["key"]:
                raise ValueError("Reader changed")
            if sync.state["phase"] == "Offline":
                sync.run_session("reconnect")
            sync.state.update(live=identity)
            if sync.state["phase"] not in ("Interrupted", "Cancelled"):
                sync.state.update(phase="Ready", last=time.time(), error="")
        except Exception:
            sync.state.update(phase="Offline", live=None)
        finally:
            sync.mutex.release()


@asynccontextmanager
async def lifespan(app):
    s.init()
    sync.state.update(
        phase="Offline", live=None, error="", done=0, total=0, progress=0, file=""
    )
    stop = threading.Event()
    app.state.stop = stop
    workers = [
        threading.Thread(target=f, args=(stop,), daemon=True)
        for f in (metadata_worker, conversions, device_worker, page_worker)
    ]
    for w in workers:
        w.start()
    yield
    stop.set()
    if getattr(app.state, "transfer", None):
        app.state.transfer.join(2)
    for w in workers:
        w.join(1)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)


@app.middleware("http")
async def protect(request: Request, call_next):
    origin = request.headers.get("origin")
    # A reverse proxy may replace Host while preserving the browser's Origin.
    public_origin = os.getenv("BOOKSYNC_PUBLIC_ORIGIN", "").rstrip("/")
    if (
        origin
        and origin != public_origin
        and urlsplit(origin).netloc != request.headers.get("host")
    ):
        return Response(status_code=403)
    r = await call_next(request)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["X-Frame-Options"] = "SAMEORIGIN"
    r.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'self'"
    )
    return r


@app.exception_handler(ValueError)
async def invalid(_, exc):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.get("/api/books")
def books(
    q: str = "",
    scope: str = "",
    page: int = 0,
    sort: str = "recent",
    grouped: bool = False,
    genre: str = "",
    status: str = "",
    starred: bool = False,
):
    result = s.listing(q, scope, page, sort, grouped, genre, status, starred)
    if result.get("pages_pending"):
        page_requests.set()
    return result


@app.get("/api/book-titles")
def book_titles():
    return s.book_titles()


@app.get("/api/genres")
def genre_options():
    return s.genre_options()


@app.get("/api/genre-fetch")
def genre_status(page: int | None = None):
    return genre_queue.status(page)


@app.post("/api/genre-fetch")
def genre_action(payload: dict):
    action = payload.get("action")
    run = payload.get("run")
    if action == "start":
        genre_queue.start()
    elif action == "cancel" and isinstance(run, str):
        genre_queue.stop(run)
    elif (
        action in ("save", "dismiss")
        and isinstance(run, str)
        and isinstance(payload.get("id"), str)
    ):
        value = payload.get("genres") if action == "save" else None
        if action == "save" and not isinstance(value, str):
            raise ValueError("Enter a genre")
        genre_queue.review(run, payload["id"], value)
    else:
        raise ValueError("Invalid genre action")
    return {}


def flag_selection(payload, key):
    ids = payload.get("ids")
    value = payload.get(key)
    if (
        not isinstance(ids, list)
        or not ids
        or not all(isinstance(i, str) for i in ids)
        or not isinstance(value, bool)
    ):
        raise ValueError(f"Expected book IDs and a boolean {key} value")
    return ids, value


@app.post("/api/reading-status")
def reading_status(payload: dict):
    ids, read = flag_selection(payload, "read")
    s.set_read(ids, read)
    return {"read": read}


@app.post("/api/starred")
def starred_books(payload: dict):
    ids, starred = flag_selection(payload, "starred")
    s.set_starred(ids, starred)
    return {"starred": starred}


@app.post("/api/books")
def upload(file: UploadFile):
    if (
        not file.filename
        or not file.filename.lower().endswith(".epub")
        or (file.size or 0) > LIMIT
    ):
        raise ValueError("Choose an EPUB up to 256 MiB")
    return s.upload(file.file.read(LIMIT + 1), file.filename)


@app.get("/api/books/{id}")
def detail(id: str):
    return s.detail(id)


@app.get("/api/books/{id}/pages")
def pages(id: str):
    return s.pagination(id)


@app.delete("/api/books/{id}")
def delete_book(id: str, payload: dict):
    if not sync.mutex.acquire(timeout=0.5):
        raise HTTPException(409, "Reader busy. Try again after sync.")
    try:
        s.delete_book(id, payload.get("hash"))
    finally:
        sync.mutex.release()
    return {}


@app.get("/api/books/{id}/file")
def download(id: str):
    b = s.get(id)
    return FileResponse(
        s.ROOT / b["path"],
        filename=Path(b["path"]).name,
        media_type="application/epub+zip",
    )


@app.get("/api/books/{id}/chapter/{idx}")
def chapter(id: str, idx: int):
    b = s.get(id)
    return {"html": Book((s.ROOT / b["path"]).read_bytes()).chapter(idx)}


@app.get("/api/cover/{key}")
def cover(key: str):
    if not re.fullmatch("[a-f0-9]{64}", key):
        raise HTTPException(404)
    data = (s.ROOT / "covers" / key).read_bytes()
    return Response(
        data, media_type=mime(data), headers={"Cache-Control": "private,max-age=604800"}
    )


@app.get("/api/metadata/search")
def search_works(title: str, author: str = "", page: int = 1):
    return metadata.search(title, author, page)


@app.get("/api/metadata/works/{work}/editions")
def list_editions(work: str, page: int = 1):
    return metadata.editions(work, page)


@app.get("/api/lookup/{code}")
def lookup(code: str):
    return metadata.lookup(code)


@app.get("/api/lookup/{code}/cover")
def candidate(code: str):
    url = metadata.lookup(code).get("cover")
    if not url:
        raise HTTPException(404)
    data = metadata.cached(url)
    return Response(data, media_type=mime(data))


@app.patch("/api/books/{id}")
def edit(id: str, payload: dict):
    with s.lock:
        b = s.get(id)
        if payload.get("hash") != b["hash"]:
            raise ValueError("Reload this book before editing")
        changes = {
            k: v.strip()
            for k, v in payload.get("fields", {}).items()
            if k in FIELDS and isinstance(v, str) and b[k] != v
        }
        for key, normalize in NORMALIZERS.items():
            if key in changes:
                changes[key] = normalize(changes[key])
        if changes.get("isbn"):
            changes["isbn"] = isbn(changes["isbn"])
            if not changes["isbn"]:
                raise ValueError("Invalid ISBN checksum")
        if any(not changes.get(k, b[k]) for k in ("title", "author")):
            raise ValueError("Title and author are required")
        sources = {"genres": ("Manual", "")} if "genres" in changes else {}
        raw_subjects = ""
        pic = None
        if payload.get("code"):
            match = metadata.lookup(payload["code"])
            if match.get("pending"):
                raise ValueError("Lookup still pending")
            for k in payload.get("selected", []):
                if k == "cover" and match["cover"]:
                    pic = metadata.cached(match["cover"])
                    sources[k] = ("Open Library", match["cover"])
                elif k in changes and changes[k] == match["fields"].get(k):
                    sources[k] = ("Open Library", match["url"])
                    if k == "genres":
                        raw_subjects = match.get("subjects", "")
                        sources[k] = sources["subjects"] = (
                            "Open Library",
                            match.get("genre_url", match["url"]),
                        )
        if not changes and not pic:
            return s.detail(id)
        data = Book((s.ROOT / b["path"]).read_bytes()).rewrite(changes, pic)
        return s.detail(
            s.ingest(data, b["path"], b, sources, raw_subjects=raw_subjects)
        )


@app.get("/api/health")
def health():
    return s.health()


@app.get("/api/health/storage")
def storage():
    return s.disk_usage()


@app.get("/api/device")
def device():
    snapshot = s.setting("scan", {})
    snapshot.pop("folders", None)
    return {
        **sync.state,
        "busy": sync.state["phase"]
        in (
            "Connecting",
            "Scanning",
            "Cancelling",
            "Finalizing",
            "Preparing",
            "Uploading",
            "Stopping",
        ),
        "scan": snapshot or None,
    }


@app.get("/api/preview")
def preview():
    return sync.preview()


@app.post("/api/device/{action}")
def action(action: str, payload: dict):
    if action == "cancel-upload":
        sync.cancel_upload()
        return {}
    if action == "cancel":
        sync.cancel_scan()
        return {}
    if action not in ("scan", "send", "update", "resume", "review", "delete"):
        raise ValueError("Invalid command")
    # Allow a short background status poll to finish before rejecting a user action.
    if not sync.mutex.acquire(timeout=0.5):
        raise HTTPException(409, "Reader busy")
    if action in ("review", "delete"):
        try:
            if action == "delete":
                sync.delete_reader_book(payload.get("path"), payload.get("token"))
            else:
                sync.review(payload["path"], payload["action"], payload.get("id", ""))
        finally:
            sync.mutex.release()
        return {}
    sync.state.update(
        phase="Connecting", live=None, error="", file="", done=0, total=0, progress=0
    )

    def execute():
        try:
            sync.run_session(
                action, payload.get("host", ""), payload.get("id", ""), app.state.stop
            )
            if sync.state["phase"] != "Cancelled":
                sync.state.update(phase="Ready", file="", progress=0, last=time.time())
        except Exception as exc:
            sync.state.update(
                phase="Interrupted", live=None, error=str(exc) or type(exc).__name__
            )
        finally:
            sync.mutex.release()

    worker = threading.Thread(target=execute, daemon=True)
    app.state.transfer = worker
    worker.start()
    return {}


@app.post("/api/retry")
def retry():
    with s.db() as c:
        c.execute("update jobs set status='queued',error='' where status='failed'")
        sends = c.execute("select 1 from jobs where kind!='convert' limit 1").fetchone()
    if sends:
        return action("resume", {})
    return {}


dist = Path(__file__).resolve().parent.parent / "dist"
if dist.is_dir():
    app.mount("/", StaticFiles(directory=dist, html=True))
