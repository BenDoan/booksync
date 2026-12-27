"""A complete scan precedes every send session. Interrupted sends are reconciled on rescan."""

import json
import re
import threading
import time
import unicodedata
from collections import defaultdict
from pathlib import PurePosixPath

import httpx

from . import store as s
from .crossink import CrossInk, discover
from .epub import digest, safe

state = {"phase": "Offline", "error": "", "file": "", "progress": 0}
mutex = threading.Lock()
transfer_gate = threading.Lock()
cancelled = threading.Event()


class ScanCancelled(Exception):
    pass


def cancel_scan():
    with transfer_gate:
        if state["phase"] != "Scanning":
            raise ValueError("No scan in progress")
        cancelled.set()
        state.update(phase="Cancelling")


class UploadCancelled(Exception):
    pass


def cancel_upload():
    with transfer_gate:
        if state["phase"] not in ("Preparing", "Uploading"):
            raise ValueError("No upload in progress")
        key = s.setting("scan")["key"]
        # Persist the stop before acknowledging it, including across server restarts.
        with s.db() as c:
            c.execute(
                "delete from jobs where kind in (?,?) and status='queued'",
                ("send:" + key, "update:" + key),
            )
        cancelled.set()
        state.update(phase="Stopping")


def upload_progress(started, n, total):
    remaining = (time.monotonic() - started) * (total - n) / n if n else None
    state.update(sent=n, progress=n / total, eta=remaining, last=time.time())
    # Disconnect only before the last byte, on firmware with staged publication.
    if n < total and state["can_abort"] and cancelled.is_set():
        raise UploadCancelled()


def check_scan():
    if cancelled.is_set():
        raise ScanCancelled()


def scan_progress(unit, path, done, total, started, found=None):
    check_scan()
    elapsed = time.monotonic() - started
    remaining = total - done
    eta = round(elapsed * remaining / done) if done else None
    state.update(
        unit=unit,
        found=found,
        file=path,
        done=done,
        total=total,
        progress=done / total if total else 0,
        eta=eta,
    )


def client():
    cfg = s.setting("reader")
    if not cfg:
        raise ValueError("Connect a reader first")
    return CrossInk(cfg["host"], cfg["port"])


def remember(device, path, size, sha, book="", revision="", decision="", info=None):
    with s.db() as c:
        c.execute(
            "insert or replace into remote values(?,?,?,?,?,?,?,?)",
            (device, path, size, sha, book, revision, decision, json.dumps(info or {})),
        )


def records(key):
    with s.db() as c:
        return {
            r["path"]: dict(r)
            for r in c.execute("select * from remote where device=?", (key,))
        }


def scan(dev, identity):
    with transfer_gate:
        cancelled.clear()
        state.update(
            phase="Scanning",
            file="",
            progress=0,
            unit="folders",
            done=0,
            total=1,
            eta=None,
        )
    started = time.monotonic()
    paths = dev.inventory(
        lambda path, n, total, found: scan_progress(
            "folders", path, n, total, started, found
        )
    )
    check_scan()
    key = identity["key"]
    prev = records(key)
    # A crash after the SD write but before DONE must not create a second upload.
    with s.db() as c:
        intents = {
            r["path"]: dict(r)
            for r in c.execute("select * from outgoing where device=?", (key,))
        }
    current = {}
    epubs = [
        (p, n)
        for p, n in paths.items()
        if n is not None and p.lower().endswith(".epub")
    ]

    started = time.monotonic()
    for i, (path, size) in enumerate(epubs):
        scan_progress("books", path, i, len(epubs), started)
        sha = dev.hashes.get(path, "")
        old = prev.get(path)
        if (
            old
            and old["size"] == size
            and path not in intents
            and (not sha or old["hash"] == sha)
        ):
            current[path] = old
            continue
        # Recover a completed write after a lost DONE without reading the SD file.
        attempt = intents.get(path)
        managed = attempt and (
            attempt["hash"] == sha if sha else attempt["size"] == size
        )
        current[path] = dict(
            device=key,
            path=path,
            size=size,
            hash=sha,
            book=attempt["book"] if managed else "",
            revision=attempt["revision"] if managed else "",
            decision="sent" if managed else "",
            info="{}",
        )
    with transfer_gate:
        check_scan()
        state.update(
            phase="Finalizing",
            done=len(epubs),
            total=len(epubs),
            unit="books",
            file="",
            progress=1,
            eta=0,
        )
    with s.lock, s.db() as c:
        c.execute("delete from outgoing where device=?", (key,))
        c.execute("delete from remote where device=?", (key,))
        c.executemany(
            "insert into remote values(:device,:path,:size,:hash,:book,:revision,:decision,:info)",
            current.values(),
        )
        s.save_scan(
            c,
            dict(
                identity,
                at=time.time(),
                count=len(epubs),
                folders=[p for p, n in paths.items() if n is None],
            ),
        )
    state.update(file="", last=time.time())
    return paths


def filename_key(name):
    return re.sub(
        r"[\W_]+", " ", unicodedata.normalize("NFKC", name).casefold()
    ).strip()


def destination(book, update=False):
    # Keep verification listings small on the reader even for a large library.
    title = safe(book["title"])
    initial = title[0].upper() if title[0].isalpha() else "_"
    suffix = "-" + book["hash"][:8] if update else ""
    return f"/Books/{initial}/{title} - {book['id'][:8]}{suffix}.epub"


def delete_token(scan_info, record):
    # Bind confirmation to the exact scan and file, including its reader and revision.
    return digest(json.dumps([scan_info["at"], record], sort_keys=True).encode())


def delete_reader_book(path, token):
    scan_info = s.setting("scan", {})
    key = scan_info.get("key")
    if not key or not isinstance(path, str):
        raise ValueError("Scan the reader first.")
    record = records(key).get(path)
    if not record or token != delete_token(scan_info, record):
        raise ValueError("The inventory changed. Refresh your preview.")
    dev = client()
    try:
        identity = dev.status()
        if identity["key"] != key or identity["device"] != scan_info["device"]:
            raise ValueError("Reader changed. Scan again.")
        dev.delete_epub(path, record["size"], record["hash"])
    except httpx.HTTPError as exc:
        reason = (
            f"HTTP {exc.response.status_code}"
            if isinstance(exc, httpx.HTTPStatusError)
            else type(exc).__name__
        )
        raise ValueError(
            f"Could not confirm reader deletion ({reason}). Scan again."
        ) from exc

    with s.lock, s.db() as c:
        c.execute("delete from remote where device=? and path=?", (key, path))
        c.execute("delete from outgoing where device=? and path=?", (key, path))
        if record["book"]:
            c.execute(
                "delete from jobs where kind in (?,?) and ref=?",
                ("send:" + key, "update:" + key, record["book"]),
            )
        scan_info["count"] = c.execute(
            "select count(*) from remote where device=?", (key,)
        ).fetchone()[0]
        s.save_scan(c, scan_info)


def preview():
    scan_info = s.setting("scan", {})
    key = scan_info.get("key", "")
    remote = records(key)
    with s.db() as c:
        books = {
            r["id"]: dict(r)
            for r in c.execute(
                "select id,title,author,hash,copy,path from books where invalid=''"
            )
        }
        hashes = dict(
            c.execute("select v.copy,b.id from copies v join books b on b.hash=v.hash")
        )
    by_name = defaultdict(set)
    by_author = defaultdict(set)
    for b in books.values():
        hashes[b["hash"]] = b["id"]
        if b["copy"]:
            hashes[b["copy"]] = b["id"]
        title = safe(b["title"])
        author = safe(b["author"])
        by_author[filename_key(author)].add(b["id"])
        for name in (
            title,
            b["title"],
            PurePosixPath(b["path"] or "").stem,
            PurePosixPath(destination(b)).stem,
            PurePosixPath(destination(b, True)).stem if b["hash"] else "",
            f"{author} - {title}",
            f"{title} - {author}",
        ):
            if keyname := filename_key(name):
                by_name[keyname].add(b["id"])
    result = {
        k: []
        for k in ("missing", "unchanged", "outdated", "device", "conflict", "ignored")
    }
    present = set()
    uncertain = set()
    occupied = {p.casefold() for p in [*remote, *scan_info.get("folders", [])]}
    unknown = []
    exact_pending = set()

    # When an update was sent alongside the old book, prefer the current revision.
    def stale(entry):
        local = books.get(entry["book"])
        return bool(
            local
            and entry["revision"] != local["hash"]
            and (
                not entry["hash"] or entry["hash"] not in (local["hash"], local["copy"])
            )
        )

    for r in sorted(remote.values(), key=stale):
        path = r["path"]
        token = delete_token(scan_info, r)
        if r["decision"] == "ignore":
            result["ignored"].append(
                dict(
                    path=path,
                    title=PurePosixPath(path).name,
                    author="",
                    deleteToken=token,
                )
            )
            continue
        id = r["book"]
        if id in books:
            b = books[id]
            kind = (
                "unchanged"
                if not r["revision"]
                or r["revision"] == b["hash"]
                or (r["hash"] and r["hash"] in (b["hash"], b["copy"]))
                else "outdated"
            )
            if id in present:
                kind = "conflict"
            result[kind].append(
                dict(
                    id=id,
                    title=b["title"],
                    author=b["author"],
                    path=path,
                    deleteToken=token,
                )
            )
            present.add(id)
        else:
            unknown.append((r, token))
    for r, token in unknown:
        path = PurePosixPath(r["path"])
        exact = hashes.get(r["hash"])
        if exact:
            choices = {exact}
            exact_pending.add(exact)
        else:
            choices = by_name.get(filename_key(path.stem), set())
            for folder in reversed(path.parts[1:-1]):
                narrowed = choices & by_author.get(filename_key(folder), set())
                if narrowed:
                    choices = narrowed
                    break
        uncertain.update(choices)
        result["device"].append(
            dict(
                path=r["path"],
                title=path.name,
                author="",
                deleteToken=token,
                exact=bool(exact),
                suggestions=[
                    dict(id=i, title=books[i]["title"], author=books[i]["author"])
                    for i in sorted(choices)[:10]
                ],
            )
        )
    for id, b in books.items():
        if id in present or id in exact_pending:
            continue
        path = destination(b)
        kind = (
            "conflict" if id in uncertain or path.casefold() in occupied else "missing"
        )
        result[kind].append(
            dict(id=id, title=b["title"], author=b["author"], path=path)
        )
    return dict(scan=scan_info, groups=result)


def review(path, action, id=""):
    scan_info = s.setting("scan")
    key = scan_info["key"]
    r = records(key).get(path)
    if not r or r["decision"] or r["book"]:
        raise ValueError("The inventory changed. Refresh your preview.")
    if action == "import":
        dev = client()
        if dev.status()["key"] != key:
            raise ValueError("Reconnect the scanned device")
        data = dev.download(path, r["size"])
        sha = digest(data)
        if r["hash"] and sha != r["hash"]:
            raise ValueError("File changed. Scan again.")
        r["hash"] = sha
        id = s.ingest(data, path)
    elif action == "ignore":
        id = ""
    elif action != "match" or not id:
        raise ValueError("Select a library book")
    revision = s.get(id)["hash"] if id else ""
    remember(key, path, r["size"], r["hash"], id, revision, action)


def run_session(command, host="", update="", stop=None):
    state.update(
        error="", live=None, phase="Connecting", progress=0, file="", done=0, total=0
    )
    if command == "scan":
        host, port = (host, 81) if host else discover()
        dev = CrossInk(host, port)
        identity = dev.status()
    else:
        dev = client()
        identity = dev.status()
        if identity["key"] != s.setting("reader")["key"] or identity[
            "key"
        ] != s.setting("scan", {}).get("key"):
            raise ValueError("Reader changed. Scan again.")
    state.update(live=identity)
    key = identity["key"]
    try:
        paths = scan(dev, identity)
    except Exception:
        if not cancelled.is_set():
            raise
        state.update(
            phase="Cancelled", live=None, file="", progress=0, eta=None, error=""
        )
        return
    if command == "scan":
        s.put("reader", dict(host=host, port=port, key=key))
        return
    groups = preview()["groups"]
    missing = {b["id"]: b["path"] for b in groups["missing"]}
    outdated = {b["id"] for b in groups["outdated"]}
    kind = "send:" + key
    with s.db() as c:
        for completed in groups["unchanged"]:
            c.execute(
                "delete from jobs where kind in (?,?) and ref=?",
                (kind, "update:" + key, completed["id"]),
            )
        if command == "send":
            for id in missing:
                s.enqueue(c, kind, id)
        if command == "update" and update in outdated:
            s.enqueue(c, "update:" + key, update)
        jobs = list(
            c.execute(
                "select kind,ref from jobs where kind in (?,?) and status='queued'",
                (kind, "update:" + key),
            )
        )
    version = s.copy_version(identity)
    # CrossInk 2.1.0 removes WS_STAGE when the uploading socket closes.
    # Unverified builds finish the current file before stopping.
    staged = bool(re.fullmatch(r"v?2[.]1[.]0(?:-x[34](?:-pro)?)?", identity["version"]))
    state.update(
        total=len(jobs),
        done=0,
        progress=0,
        eta=None,
        unit="upload",
        sent=0,
        size=0,
        can_abort=staged,
    )
    # FAT is case-insensitive. Keep the spelling reported by the reader for
    # upload verification and matching the next scan against outgoing records.
    entries = {p.casefold(): p for p in paths}
    for job, id in jobs:
        if stop and stop.is_set():
            return
        try:
            if id in (outdated if job != kind else missing):
                with s.lock:
                    book = s.get(id)
                    with transfer_gate:
                        if cancelled.is_set():
                            break
                        state.update(
                            file=book["title"],
                            phase="Preparing",
                            progress=0,
                            sent=0,
                            size=0,
                            eta=None,
                        )
                    if (
                        not book["copy"]
                        or book["version"] != version
                        or not s.copy_path(book, version).exists()
                    ):
                        s.convert(id)
                        book = s.get(id)
                    data = s.copy_path(book, version).read_bytes()
                target = PurePosixPath(destination(book, update=job != kind))
                folder = PurePosixPath("/")
                for name in target.parent.parts[1:]:
                    directory = str(folder / name)
                    existing = entries.get(directory.casefold())
                    if existing is None:
                        folder /= dev.mkdir(str(folder), name)
                        entries[directory.casefold()] = str(folder)
                        paths[str(folder)] = None
                    elif paths[existing] is None:
                        folder = PurePosixPath(existing)
                    else:
                        raise ValueError(f"A file blocks the reader folder {existing}.")
                path = str(folder / target.name)
                sha = digest(data)
                with transfer_gate:
                    if cancelled.is_set():
                        break
                    state.update(phase="Uploading", size=len(data))
                with s.db() as c:
                    c.execute(
                        "insert or replace into outgoing values(?,?,?,?,?,?)",
                        (key, path, sha, id, book["hash"], len(data)),
                    )
                started = time.monotonic()
                try:
                    dev.upload(
                        path, data, lambda n, total: upload_progress(started, n, total)
                    )
                except UploadCancelled:
                    with s.db() as c:
                        c.execute(
                            "delete from outgoing where device=? and path=?",
                            (key, path),
                        )
                    break
                remember(key, path, len(data), sha, id, book["hash"])
                with s.db() as c:
                    c.execute(
                        "delete from outgoing where device=? and path=?", (key, path)
                    )
                paths[path] = len(data)
            with s.db() as c:
                c.execute("delete from jobs where kind=? and ref=?", (job, id))
            state.update(done=state["done"] + 1, last=time.time())
        except Exception as exc:
            with s.db() as c:
                c.execute(
                    "update jobs set status='failed',error=? where kind=? and ref=?",
                    (str(exc) or type(exc).__name__, job, id),
                )
            raise

    with transfer_gate:
        if cancelled.is_set():
            state.update(phase="Cancelled", eta=None, error="", file="", progress=0)
        else:
            state.update(phase="Finalizing")


def session(*args, **kwargs):
    with mutex:
        try:
            run_session(*args, **kwargs)
            if state["phase"] != "Cancelled":
                state.update(phase="Ready", file="", progress=0, last=time.time())
        except Exception as exc:
            state.update(
                phase="Interrupted", live=None, error=str(exc) or type(exc).__name__
            )
