import heapq
import json
import os
import sqlite3
import stat
import tempfile
import threading
import time
import unicodedata
import uuid
import zipfile
import logging
from contextlib import contextmanager
from pathlib import Path

from .epub import (
    FIELDS,
    VERSION,
    X3_VERSION,
    Book,
    digest,
    image,
    isbn,
    safe,
    package,
    subjects,
)

from .genres import classify
from .normalize import NORMALIZERS, suggested_title

ROOT = Path(os.getenv("BOOKSYNC_DATA", "data")).resolve()
lock = threading.RLock()


@contextmanager
def db():
    conn = sqlite3.connect(ROOT / "index.sqlite", timeout=20)
    conn.row_factory = sqlite3.Row
    conn.create_function(
        "has_genre",
        2,
        lambda tags, genre: genre in tags.casefold().split("; "),
        deterministic=True,
    )
    conn.create_function("suggested_title", 2, suggested_title, deterministic=True)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def title_author_key(title, author):
    def fold(value):
        return unicodedata.normalize("NFC", " ".join((value or "").split()).casefold())

    title, author = fold(title), fold(author)
    if title in ("", "untitled", "unknown") or author in (
        "",
        "unknown",
        "unknown author",
    ):
        return None
    return json.dumps([title, author], ensure_ascii=False)


def init():
    for name in ("library", "covers", "copies", "invalid"):
        (ROOT / name).mkdir(exist_ok=True, parents=True)
    with db() as c:
        c.executescript("""
        pragma journal_mode=WAL;
        create table if not exists books(
          id text primary key, title text, author text, isbn text, publisher text, language text,
          date text, description text, path text unique, hash text unique, added real, chapters int,
          cover text, sample text, invalid text, isbn_ok int, copy text default '', version text default '');
        create virtual table if not exists search using fts5(id unindexed,title,author,isbn,publisher, tokenize='unicode61 remove_diacritics 2');
        create index if not exists by_isbn on books(isbn);
        create index if not exists by_title on books(title collate nocase,author collate nocase);
        create index if not exists by_copy on books(copy);
        create table if not exists pagination(hash text primary key,pages int,estimated int);
        create table if not exists copies(hash text,version text,copy text,primary key(hash,version));
        create index if not exists by_variant on copies(copy);
        insert or ignore into copies select hash,version,copy from books where copy<>'';
        create table if not exists history(id text, field text, value text, previous text, source text, url text, stamp real);
        create index if not exists by_book on history(id,stamp);
        create table if not exists jobs(kind text, ref text, status text, error text default '', primary key(kind,ref));
        create table if not exists genre_queue(
          id text primary key, run text, hash text, status text default 'pending',
          suggestion text default '', raw text default '', url text default '', reason text default '');
        create index if not exists genre_status on genre_queue(status);
        create table if not exists settings(key text primary key,value text);
        create table if not exists outgoing(device text,path text,hash text,book text,revision text,primary key(device,path));
        create table if not exists remote(device text,path text,size int,hash text,book text,revision text,decision text,info text,primary key(device,path));
        create table if not exists requests(url text primary key,status text,body blob,until real,attempt int);
        delete from pagination where pages is null;
        update jobs set status='queued' where status='running';
        """)
        if "error" not in {
            row["name"] for row in c.execute("pragma table_info(requests)")
        }:
            c.execute("alter table requests add column error text")
        if "size" not in {
            row["name"] for row in c.execute("pragma table_info(outgoing)")
        }:
            c.execute("alter table outgoing add column size integer")
        if "title_author" not in {
            row["name"] for row in c.execute("pragma table_info(books)")
        }:
            c.execute("begin")
            c.execute("alter table books add column title_author text")
            c.create_function("title_author_key", 2, title_author_key)
            c.execute(
                "update books set title_author=title_author_key(title,author) where invalid=''"
            )
        c.execute("create index if not exists by_title_author on books(title_author)")
        columns = {row["name"] for row in c.execute("pragma table_info(books)")}
        if "has_read" not in columns:
            c.execute(
                "alter table books add column has_read integer not null default 0"
            )
        if "starred" not in columns:
            c.execute("alter table books add column starred integer not null default 0")
        if "genres" not in columns:
            # Read only the package metadata once, without loading whole EPUBs.
            if not c.in_transaction:
                c.execute("begin")
            c.execute("alter table books add column genres text not null default ''")
            for row in c.execute(
                "select id,path,added from books where invalid=''"
            ).fetchall():
                try:
                    with zipfile.ZipFile(ROOT / row["path"]) as z:
                        tags = subjects(package(z)[1].find("{*}metadata"))
                except (
                    OSError,
                    ValueError,
                    KeyError,
                    AttributeError,
                    SyntaxError,
                    zipfile.BadZipFile,
                    RuntimeError,
                ):
                    logging.getLogger(__name__).warning(
                        "Cannot read genres from %s", row["path"]
                    )
                    continue
                if tags:
                    labels = classify(tags)
                    c.execute(
                        "update books set genres=? where id=?", (labels, row["id"])
                    )
                    for field, value in (("subjects", tags), ("genres", labels)):
                        if value:
                            c.execute(
                                "insert into history values(?, ?, ?, '', 'EPUB', '', ?)",
                                (row["id"], field, value, row["added"]),
                            )
        activate_copies(c, copy_version())


def copy_version(scan=None):
    if scan is None:
        scan = setting("scan", {})
    return X3_VERSION if scan.get("device") == "X3" else VERSION


def activate_copies(c, version):
    # books.copy is the ready indicator for the last scanned reader.
    c.execute(
        """update books set copy=coalesce(
            (select copy from copies where hash=books.hash and version=?), ''
        ), version=? where invalid='' and version<>?""",
        (version, version, version),
    )
    c.execute(
        """insert or ignore into jobs(kind,ref,status)
        select 'convert',id,'queued' from books where invalid='' and copy=''""",
    )


def save_scan(c, scan):
    version = copy_version(scan)
    if version != copy_version():
        # A running worker may still be clearing its job after releasing the lock.
        c.execute("delete from jobs where kind='convert'")
        activate_copies(c, version)
    c.execute("insert or replace into settings values('scan',?)", (json.dumps(scan),))


def setting(key, default=None):
    with db() as c:
        row = c.execute("select value from settings where key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default


def put(key, value):
    with db() as c:
        c.execute(
            "insert or replace into settings values(?,?)", (key, json.dumps(value))
        )


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)


def get(id):
    with db() as c:
        row = c.execute("select * from books where id=?", (id,)).fetchone()
        if not row:
            raise ValueError("Book not found")
        book = dict(row)
        for key, normalize in NORMALIZERS.items():
            book[key] = normalize(book[key])
        return book


def detail(id):
    book = get(id)
    del book["sample"]
    book["suggested_title"] = suggested_title(book["title"], book["language"])
    try:
        book["file_size"] = (ROOT / book["path"]).stat().st_size
    except OSError:
        book["file_size"] = None
    with db() as c:
        book["history"] = [
            dict(r)
            for r in c.execute(
                "select * from history where id=? order by stamp desc", (id,)
            )
        ]
    for entry in book["history"]:
        if normalize := NORMALIZERS.get(entry["field"]):
            for k in ("value", "previous"):
                entry[k] = normalize(entry[k])
    return book


def pagination(id):
    # Release the library lock before parsing the chapter text.
    with lock, db() as c:
        book = get(id)
        if book["invalid"]:
            raise ValueError("Unreadable EPUB")
        sha = book["hash"]
        row = c.execute(
            "select pages,estimated from pagination where hash=? and pages is not null",
            (sha,),
        ).fetchone()
        if row:
            return dict(pages=row[0], estimated=bool(row[1]))
        data = (ROOT / book["path"]).read_bytes()
    result = Book(data).pages()
    with db() as c:
        c.execute(
            "insert or replace into pagination select hash,?,? from books where id=? and hash=?",
            (result["pages"], result["estimated"], id, sha),
        )
    return result


MISSING_PAGES = """from books left join pagination using(hash)
    where invalid='' and books.hash is not null and pagination.hash is null"""


def index_pages(stop):
    with db() as c:
        pending = c.execute("select id,books.hash " + MISSING_PAGES).fetchall()
    for id, sha in pending:
        if stop.is_set():
            break
        try:
            pagination(id)
        except Exception:
            logging.exception("Could not count pages for book %s", id)
            # Skip this revision until restart. Opening the book can still retry.
            with db() as c:
                c.execute(
                    "insert or ignore into pagination(hash) select hash from books where id=? and hash=?",
                    (id, sha),
                )


def delete_book(id, expected_hash):
    with lock:
        b = get(id)
        if expected_hash != b["hash"]:
            raise ValueError("Reload this book before deleting")
        path = ROOT / b["path"]
        if path.exists() and digest(path.read_bytes()) != expected_hash:
            raise ValueError("The EPUB changed on disk. Check it before deleting.")
        # Keep the file available for rollback until SQLite commits.
        staged = path.with_name("." + id + ".deleting")
        if path.exists():
            path.rename(staged)
        try:
            with db() as c:
                c.execute("delete from jobs where ref=?", (id,))
                c.execute("delete from outgoing where book=?", (id,))
                c.execute(
                    "update remote set book='',revision='',decision='' where book=?",
                    (id,),
                )
                for table in ("genre_queue", "history", "search", "books"):
                    c.execute(f"delete from {table} where id=?", (id,))
                c.execute("delete from pagination where hash=?", (expected_hash,))
                c.execute("delete from copies where hash=?", (expected_hash,))
                remove_cover = (
                    b["cover"]
                    and not c.execute(
                        "select 1 from books where cover=?", (b["cover"],)
                    ).fetchone()
                )
        except Exception:
            if staged.exists():
                staged.rename(path)
            raise
        staged.unlink(missing_ok=True)
        for copy in (ROOT / "copies").glob(expected_hash + "-*.epub"):
            copy.unlink(missing_ok=True)
        if remove_cover:
            (ROOT / "covers" / b["cover"]).unlink(missing_ok=True)
        if not b["invalid"]:
            for directory in (path.parent, path.parent.parent):
                try:
                    directory.rmdir()
                except OSError:
                    break


def enqueue(c, kind, ref):
    c.execute(
        "insert or replace into jobs(kind,ref,status) values(?,?,'queued')", (kind, ref)
    )


def ingest(data, filename, old=None, sources=None, *, raw_subjects=""):
    return _ingest(
        data, filename, old, sources, match_metadata=False, raw_subjects=raw_subjects
    )[0]


def upload(data, filename):
    id, duplicate = _ingest(data, filename, None, None, match_metadata=True)
    return {**detail(id), "duplicate": duplicate}


def _ingest(data, filename, old, sources, *, match_metadata, raw_subjects=""):
    sha = digest(data)
    id = old["id"] if old else uuid.uuid4().hex
    with lock, db() as c:
        found = c.execute(
            "select id from books where hash=? or hash in (select hash from copies where copy=?)",
            (sha, sha),
        ).fetchone()
        if found and found[0] != id:
            if old:
                raise ValueError("That file already belongs to another book")
            return found[0], True
        error = cover = ""
        chapters = 0
        try:
            b = Book(data)
            if b.zip.testzip():
                raise ValueError("Corrupt archive")
            fields = b.fields
            chapters = len(b.spine)
            pic = b.cover()
        except Exception as exc:
            if old:
                raise ValueError("Could not validate updated EPUB") from exc
            error = str(exc) or "Unreadable EPUB"
            fields = dict.fromkeys(FIELDS, "")
        key = title_author_key(fields["title"], fields["author"])
        if match_metadata and key:
            match = c.execute(
                "select id from books where title_author=? and invalid='' order by added,id limit 1",
                (key,),
            ).fetchone()
            if match:
                return match["id"], True
        if not error and pic:
            try:
                thumb = image(pic, (420, 630))
            except (OSError, ValueError):
                pass  # An unsupported cover need not disqualify an otherwise readable book.
            else:
                cover = digest(pic)
                atomic(ROOT / "covers" / cover, thumb)
        fields["title"] = fields["title"] or Path(filename).stem or "Untitled"
        fields["author"] = fields["author"] or "Unknown"
        title = safe(fields["title"])
        folder = Path("library") / safe(fields["author"]) / title
        path = (
            folder / (title + ".epub")
            if not error
            else Path("invalid") / (id + ".epub")
        )
        if (ROOT / path).exists() and str(path) != (old or {}).get("path"):
            path = folder / (title + "-" + id[:8] + ".epub")
            if (ROOT / path).exists() and str(path) != (old or {}).get("path"):
                raise ValueError("Path already in use")
        now = time.time()
        if not old:
            raw_subjects = fields["genres"]
            fields["genres"] = classify(raw_subjects)
        elif "genres" not in (sources or {}) and fields["genres"] != old["genres"]:
            # Unrelated metadata changes must not restore noisy publisher subjects.
            if classify(fields["genres"]) == old["genres"]:
                fields["genres"] = old["genres"]
        values = {**fields, "cover": cover}
        if raw_subjects:
            values["subjects"] = raw_subjects
        for k, v in values.items():
            prev = (old or {}).get(k, "")
            if v != prev:
                source, url = (sources or {}).get(k, ("Manual" if old else "EPUB", ""))
                c.execute(
                    "insert into history values(?,?,?,?,?,?,?)",
                    (id, k, v, prev, source, url, now),
                )
        c.execute("delete from search where id=?", (id,))
        c.execute(
            "insert into search values(?,?,?,?,?)",
            (
                id,
                fields["title"],
                fields["author"],
                fields["isbn"],
                fields["publisher"],
            ),
        )
        c.execute(
            """insert or replace into books(id,title,author,isbn,publisher,language,date,description,genres,path,hash,added,chapters,cover,sample,invalid,isbn_ok,title_author,has_read,starred)
        values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                id,
                *[fields[k] for k in FIELDS],
                str(path),
                sha,
                old["added"] if old else now,
                chapters,
                cover,
                "",
                error,
                bool(isbn(fields["isbn"])),
                key,
                old["has_read"] if old else 0,
                old["starred"] if old else 0,
            ),
        )
        if not error:
            enqueue(c, "convert", id)
        if fields["genres"]:
            c.execute("update genre_queue set status='resolved' where id=?", (id,))
        atomic(ROOT / path, data)
        c.commit()
        if old and old["path"] != str(path):
            (ROOT / old["path"]).unlink(missing_ok=True)
    return id, False


def copy_path(book, version=None):
    return (
        ROOT / "copies" / (book["hash"] + "-" + (version or copy_version()) + ".epub")
    )


def convert(id):
    with lock:
        book = get(id)
        version = copy_version()
        path = copy_path(book, version)
        if not path.exists():
            data = (ROOT / book["path"]).read_bytes()
            atomic(path, Book(data).rewrite(optimize=True, version=version))
        sha = digest(path.read_bytes())
        with db() as c:
            c.execute(
                "insert or replace into copies values(?,?,?)",
                (book["hash"], version, sha),
            )
            c.execute(
                "update books set copy=?,version=? where id=? and hash=?",
                (sha, version, id, book["hash"]),
            )


FILTERS = {
    "missing_genres": "invalid='' and genres=''",
    "capitalization": "invalid='' and suggested_title(title,language) is not null",
    "invalid": "invalid<>''",
    "covers": "invalid='' and cover=''",
    "isbn": "invalid='' and isbn_ok=0",
    "duplicates": """invalid='' and (isbn_ok and isbn in (select isbn from books where isbn_ok group by isbn having count(*)>1)
      or (title collate nocase,author collate nocase) in (select title,author from books where invalid='' group by title collate nocase,author collate nocase having count(*)>1))""",
    "failed": "id in (select ref from jobs where status='failed')",
    "ready": "copy<>''",
}


def duplicate_groups(c, where, args, order, page):
    # Search selects groups, but never hides the other members of a match.
    rows = c.execute(
        f"""
        select id,title,author,cover,invalid,isbn,isbn_ok,copy,genres,has_read,starred,path,publisher,date,pages,estimated,
               min(id) over (partition by title collate nocase, author collate nocase) as pair,
               ({where}) as hit
        from books left join pagination using(hash) where {FILTERS["duplicates"]} order by {order},id
    """,
        args,
    )
    buckets = {}
    books = {}
    hits = set()
    for row in rows:
        book = dict(row)
        id = book["id"]
        if book.pop("hit"):
            hits.add(id)
        pair = book.pop("pair")
        books[id] = book
        if book["isbn_ok"]:
            buckets.setdefault(("ISBN", book["isbn"]), []).append(id)
        buckets.setdefault(("title and author", pair), []).append(id)

    # Combine reasons only when the membership is identical. An ISBN match
    # between A/B and a title match between B/C do not imply a match for A/C.
    groups = {}
    matched = set()
    for (reason, _), ids in buckets.items():
        if len(ids) < 2 or hits.isdisjoint(ids):
            continue
        groups.setdefault(tuple(ids), []).append(reason)
        matched.update(ids)
    visible = []
    for ids, reasons in list(groups.items())[page * 12 : (page + 1) * 12]:
        members = [books[id] for id in ids]
        for book in members:
            book["date"] = NORMALIZERS["date"](book["date"])
        visible.append(dict(reasons=reasons, books=members))
    return dict(
        total=len(matched),
        group_count=len(groups),
        groups=visible,
        books=list({b["id"]: b for g in visible for b in g["books"]}.values()),
    )


def book_titles():
    with db() as c:
        titles = [
            " ".join(row[0].split()) for row in c.execute("select title from books")
        ]
    return sorted(titles, key=str.casefold)


def genre_options():
    with db() as c:
        tags = {}
        for row in c.execute("select distinct genres from books where genres<>''"):
            for name in row[0].split("; "):
                tags.setdefault(name.casefold(), name)
    return sorted(tags.values(), key=str.casefold)


def set_read(ids, read):
    _set_flag(ids, "update books set has_read=? where id=?", read)


def set_starred(ids, starred):
    _set_flag(ids, "update books set starred=? where id=?", starred)


def _set_flag(ids, statement, value):
    with lock, db() as c:
        for id in set(ids):
            if not c.execute(statement, (value, id)).rowcount:
                raise ValueError("Book not found. Refresh your selection.")


def listing(
    query="",
    scope="",
    page=0,
    sort="recent",
    grouped=False,
    genre="",
    status="",
    starred=False,
):
    import re

    grouped = grouped and scope == "duplicates"
    where = "1" if grouped else FILTERS.get(scope, "1")
    args = []
    if genre:
        where += " and has_genre(genres, ?)"
        args.append(genre.casefold())
    if starred:
        where += " and starred=1"
    if status in ("read", "unread"):
        where += " and has_read=?"
        args.append(status == "read")
    words = re.findall(r"\w+", isbn(query) or query)[:12]
    if words:
        where += " and id in (select id from search where search match ?)"
        args.append(" ".join('"' + w + '"*' for w in words))
    order = {
        "title": "title collate nocase",
        "author": "author collate nocase",
        "pages": "pages asc nulls last, title collate nocase",
        "pages_desc": "pages desc nulls last, title collate nocase",
    }.get(sort, "added desc")
    with db() as c:
        c.execute("begin")
        if grouped:
            result = duplicate_groups(c, where, args, order, page)
        else:
            total = c.execute(
                "select count(*) from books where " + where, args
            ).fetchone()[0]
            rows = c.execute(
                f"""select id,title,author,cover,invalid,isbn,isbn_ok,copy,genres,has_read,starred,pages,estimated
                from books left join pagination using(hash) where {where} order by {order},id limit 48 offset ?""",
                [*args, page * 48],
            )
            result = {"total": total, "books": [dict(r) for r in rows]}
        if sort in ("pages", "pages_desc"):
            result["pages_pending"] = c.execute(
                "select count(*) " + MISSING_PAGES
            ).fetchone()[0]
        return result


def disk_usage():
    """Measure allocated space under BOOKSYNC_DATA, like du on Debian."""
    sizes = dict(library=0, copies=0, covers=0, other=0)
    file_sizes = {}
    seen = set()

    def count(info, category):
        identity = (info.st_dev, info.st_ino)
        if identity not in seen:
            seen.add(identity)
            sizes[category] += info.st_blocks * 512

    def on_error(exc):
        if not isinstance(exc, FileNotFoundError):
            raise exc

    for folder, dirs, files, fd in os.fwalk(ROOT, onerror=on_error):
        parts = Path(folder).relative_to(ROOT).parts
        category = parts[0] if parts and parts[0] in sizes else "other"
        count(os.fstat(fd), category)
        for name in files + dirs:
            try:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                continue  # SQLite sidecars and temporary files can disappear.
            count(info, name if not parts and name in sizes else category)
            if category == "library" and stat.S_ISREG(info.st_mode):
                file_sizes[str(Path(*parts, name))] = info.st_size

    # Reuse the storage scan, ranking only catalogued EPUBs by file length.
    with db() as c:
        rows = c.execute(
            "select id,title,author,cover,path from books where invalid='' order by id"
        )
        largest = heapq.nlargest(
            10,
            (row for row in rows if row["path"] in file_sizes),
            key=lambda row: file_sizes[row["path"]],
        )
    return dict(
        total=sum(sizes.values()),
        **sizes,
        largest=[
            dict(
                id=row["id"],
                title=row["title"],
                author=row["author"],
                cover=row["cover"],
                file_size=file_sizes[row["path"]],
            )
            for row in largest
        ],
    )


def health():
    with db() as c:
        counts = {
            k: c.execute("select count(*) from books where " + v).fetchone()[0]
            for k, v in FILTERS.items()
        }
        fails = [dict(r) for r in c.execute("select * from jobs where status='failed'")]
        return dict(
            counts,
            total=c.execute("select count(*) from books").fetchone()[0],
            jobs=fails,
            failed=len(fails),
        )
