"""Durable genre-only proposals. Only explicit review can write a book."""

import json
import uuid

from . import metadata, store as s
from .epub import Book, isbn
from .normalize import genres

PAGE = 40


def start():
    with s.lock, s.db() as c:
        c.execute("begin immediate")
        if c.execute(
            "select 1 from genre_queue where status in ('pending','ready')"
        ).fetchone():
            raise ValueError("Finish or dismiss the current genre review first.")
        c.execute("delete from genre_queue")
        c.execute(
            f"""insert into genre_queue(id,run,hash)
            select id,?,hash from books where {s.FILTERS["missing_genres"]} order by title collate nocase""",
            (uuid.uuid4().hex,),
        )


def stop(run):
    with s.db() as c:
        c.execute(
            "update genre_queue set status='cancelled' where run=? and status='pending'",
            (run,),
        )


def status(page=None):
    with s.db() as c:
        counts = dict(
            c.execute("select status,count(*) from genre_queue group by status")
        )
        run = c.execute("select run from genre_queue limit 1").fetchone()
        result = dict(run=run[0] if run else "", total=sum(counts.values()), **counts)
        if page is not None:
            result["items"] = [
                dict(r)
                for r in c.execute(
                    """select q.*, b.title, b.author from genre_queue q
                join books b on q.id=b.id where q.status in ('ready','skipped','failed')
                order by q.status='ready' desc, q.rowid limit ? offset ?""",
                    (PAGE, max(0, page) * PAGE),
                )
            ]
            result["page_size"] = PAGE
        return result


def lookup(book):
    code = isbn(book["isbn"] or "")
    if code:
        url = f"{metadata.BASE}/isbn/{code}.json"
    else:
        key = s.title_author_key(book["title"], book["author"])
        if not key:
            return "", "", ""
        result = metadata.search(book["title"], book["author"])
        if result.get("pending"):
            return None
        matches = [
            w
            for w in result["works"]
            if s.title_author_key(w["title"], w["author"]) == key
        ]
        if len(matches) != 1 or result["more"]:
            return "", "", ""
        url = f"{metadata.BASE}/works/{matches[0]['id']}.json"
    data = metadata.cached(url)
    if data is None:
        return None
    return metadata.genre_match(json.loads(data or b"{}"), url)


def tick():
    with s.db() as c:
        row = c.execute("""select q.run,q.hash,q.id,b.title,b.author,b.isbn,b.hash as current
            from genre_queue q join books b on q.id=b.id where q.status='pending'
            order by q.rowid limit 1""").fetchone()
    if not row:
        return
    reason = suggestion = raw = url = ""
    try:
        if row["hash"] != row["current"]:
            raise ValueError("Book changed. Run the lookup again.")
        result = lookup(row)
        if result is None:
            return
        suggestion, raw, url = result
        state = "ready" if suggestion else "skipped"
        if not suggestion:
            reason = (
                "No recognized genre." if url else "No unique match. Check the ISBN."
            )
    except (ValueError, TypeError, AttributeError, KeyError) as exc:
        state, reason = "failed", str(exc)
    with s.db() as c:
        c.execute(
            """update genre_queue set status=?, suggestion=?,raw=?,url=?,reason=?
            where id=? and run=? and status='pending'""",
            (state, suggestion, raw, url, reason, row["id"], row["run"]),
        )


def review(run, id, value):
    with s.lock:
        with s.db() as c:
            row = c.execute(
                "select * from genre_queue where id=? and run=? and status='ready'",
                (id, run),
            ).fetchone()
            if not row:
                raise ValueError("This suggestion is no longer available.")
            if value is None:
                c.execute("update genre_queue set status='dismissed' where id=?", (id,))
                return
        book = s.get(id)
        if book["hash"] != row["hash"] or book["genres"]:
            raise ValueError(
                "This book changed. Dismiss this suggestion and check it again."
            )
        tags = genres(value)
        if not tags:
            raise ValueError("Enter a genre or dismiss this suggestion.")
        source = ("Open Library", row["url"])
        sources = {
            "subjects": source,
            "genres": source if tags == row["suggestion"] else ("Manual", ""),
        }
        data = Book((s.ROOT / book["path"]).read_bytes()).rewrite({"genres": tags})
        s.ingest(data, book["path"], book, sources, raw_subjects=row["raw"])
