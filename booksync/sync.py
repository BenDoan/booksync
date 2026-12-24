"""A complete scan precedes every send session. Interrupted sends are reconciled on rescan."""

import json
import threading
import time
from collections import defaultdict

from . import store as s
from .crossink import CrossInk, discover
from .epub import Book, digest, safe

state = {"phase": "Offline", "error": "", "file": "", "progress": 0}
mutex = threading.Lock()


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


def inspect(data):
    try:
        book = Book(data)
        return dict(
            title=book.fields["title"],
            author=book.fields["author"],
            isbn=book.fields["isbn"],
            sample=book.fingerprint(),
        )
    except Exception:
        return {"invalid": True}


def scan(dev, identity):
    state.update(phase="Scanning", file="", progress=0)
    paths = dev.inventory()
    key = identity["key"]
    prev = records(key)
    # A crash after the SD write but before DONE must not create a second upload.
    with s.db() as c:
        intents = {
            r["path"]: dict(r)
            for r in c.execute("select * from outgoing where device=?", (key,))
        }
    current = {}
    for path, size in paths.items():
        if size is None or not path.lower().endswith(".epub"):
            continue
        old = prev.get(path)
        if old and old["size"] == size and path not in intents:
            current[path] = old
            continue
        state.update(file=path)
        data = dev.download(path, size)
        sha = digest(data)
        attempt = intents.get(path)
        managed = attempt and attempt["hash"] == sha
        current[path] = dict(
            device=key,
            path=path,
            size=size,
            hash=sha,
            book=attempt["book"] if managed else "",
            revision=attempt["revision"] if managed else "",
            decision="sent" if managed else "",
            info=json.dumps({} if managed else inspect(data)),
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
                folders=[p for p, n in paths.items() if n is None],
            ),
        )
    state.update(file="", last=time.time())
    return paths


def signature(words):
    import zlib

    return sorted({zlib.crc32(w.encode()) for w in words})[:48]


def destination(book, update=False):
    # Keep verification listings small on the reader even for a large library.
    title = safe(book["title"])
    initial = title[0].upper() if title[0].isalpha() else "_"
    suffix = "-" + book["hash"][:8] if update else ""
    return f"/Books/{initial}/{title} - {book['id'][:8]}{suffix}.epub"


def preview():
    scan_info = s.setting("scan", {})
    key = scan_info.get("key", "")
    remote = records(key)
    with s.db() as c:
        books = {
            r["id"]: dict(r)
            for r in c.execute(
                "select id,title,author,hash,copy,version,isbn from books where invalid=''"
            )
        }
        hashes = dict(
            c.execute("select v.copy,b.id from copies v join books b on b.hash=v.hash")
        )
    by_isbn = defaultdict(list)
    for b in books.values():
        hashes[b["hash"]] = b["id"]
        if b["copy"]:
            hashes[b["copy"]] = b["id"]
        if b["isbn"]:
            by_isbn[b["isbn"]].append(b["id"])
    result = {k: [] for k in ("missing", "unchanged", "outdated", "device", "conflict")}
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
            and entry["hash"] not in (local["hash"], local["copy"])
        )

    for r in sorted(remote.values(), key=stale):
        path = r["path"]
        if r["decision"] == "ignore":
            continue
        id = r["book"]
        if id in books:
            b = books[id]
            kind = (
                "unchanged"
                if not r["revision"]
                or r["revision"] == b["hash"]
                or r["hash"] in (b["hash"], b["copy"])
                else "outdated"
            )
            if id in present:
                kind = "conflict"
            result[kind].append(
                dict(id=id, title=b["title"], author=b["author"], path=path)
            )
            present.add(id)
        else:
            unknown.append(r)
    samples = None
    for r in unknown:
        info = json.loads(r["info"])
        choices = set(by_isbn.get(info.get("isbn"), []))
        exact = hashes.get(r["hash"])
        if exact:
            choices = {exact}
            exact_pending.add(exact)
        words = set(info.get("sample", "").split()) if not exact else set()
        if words:
            if samples is None:
                with s.db() as c:
                    # Compact token signatures keep thousands of full text samples out of RAM.
                    samples = defaultdict(set)
                    for row in c.execute(
                        "select id,sample from books where invalid=''"
                    ):
                        for token in signature(row[1].split()):
                            samples[token].add(row[0])
            sig = signature(words)
            counts = defaultdict(int)
            for token in sig:
                for id in samples.get(token, ()):
                    counts[id] += 1
            choices.update(id for id, n in counts.items() if n >= 0.72 * len(sig))
        uncertain.update(choices)
        result["device"].append(
            dict(
                path=r["path"],
                title=info.get("title") or r["path"].split("/")[-1],
                author=info.get("author", ""),
                exact=bool(exact),
                suggestions=[
                    dict(id=i, title=books[i]["title"]) for i in sorted(choices)[:10]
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
        if digest(data) != r["hash"]:
            raise ValueError("File changed. Scan again.")
        id = s.ingest(data, path)
    elif action == "ignore":
        id = ""
    elif action != "match" or not id:
        raise ValueError("Select a library book")
    revision = s.get(id)["hash"] if id else ""
    remember(key, path, r["size"], r["hash"], id, revision, action)


def run_session(command, host="", update="", stop=None):
    state.update(error="", phase="Connecting", progress=0, file="", done=0, total=0)
    if command == "scan":
        host, port = (host, 81) if host else discover()
        dev = CrossInk(host, port)
        identity = dev.status()
        s.put("reader", dict(host=host, port=port, key=identity["key"]))
    else:
        dev = client()
        identity = dev.status()
        if identity["key"] != s.setting("reader")["key"] or identity[
            "key"
        ] != s.setting("scan", {}).get("key"):
            raise ValueError("Reader changed. Scan again.")
    key = identity["key"]
    paths = scan(dev, identity)
    if command == "scan":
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
    state.update(total=len(jobs))
    for job, id in jobs:
        if stop and stop.is_set():
            return
        try:
            if id in (outdated if job != kind else missing):
                with s.lock:
                    book = s.get(id)
                    state.update(file=book["title"], phase="Preparing", progress=0)
                    if (
                        not book["copy"]
                        or book["version"] != version
                        or not s.copy_path(book, version).exists()
                    ):
                        s.convert(id)
                        book = s.get(id)
                    data = s.copy_path(book, version).read_bytes()
                path = destination(book, update=job != kind)
                folder = path.rsplit("/", 1)[0]
                for directory in ("/Books", folder):
                    if directory not in paths:
                        parent, name = directory.rsplit("/", 1)
                        dev.mkdir(parent or "/", name)
                        paths[directory] = None
                sha = digest(data)
                with s.db() as c:
                    c.execute(
                        "insert or replace into outgoing values(?,?,?,?,?)",
                        (key, path, sha, id, book["hash"]),
                    )
                state.update(phase="Uploading")
                dev.upload(
                    path,
                    data,
                    lambda n, total: state.update(progress=n / total, last=time.time()),
                )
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


def session(*args, **kwargs):
    with mutex:
        try:
            run_session(*args, **kwargs)
            state.update(phase="Ready", file="", progress=0, last=time.time())
        except Exception as exc:
            state.update(phase="Interrupted", error=str(exc) or type(exc).__name__)
