"""All Open Library traffic, including redirects and cover bytes, shares one queue."""

import email.utils
import json
import math
import os
import re
import socket
import ssl
import time
from http import HTTPStatus
from urllib.parse import urlencode, urljoin, urlsplit

import httpx

from . import store as s
from .epub import image, isbn
from .normalize import language, publication_date

BASE = "https://openlibrary.org"
COVERS = "https://covers.openlibrary.org"
TTL = 7 * 86400
TIMEOUT = 15


def cached(url, redirects=0):
    if redirects > 5:
        raise ValueError("Too many redirects from Open Library")
    with s.db() as c:
        row = c.execute("select * from requests where url=?", (url,)).fetchone()
        if not row or (row["status"] != "pending" and row["until"] < time.time()):
            c.execute(
                "insert or replace into requests(url,status,body,until,attempt) values(?,'pending',null,0,0)",
                (url,),
            )
            return None
        if row["status"] == "pending":
            return None
        if row["status"] == "redirect":
            target = row["body"].decode()
        elif row["status"] == "failed":
            reason = row["error"] or "Open Library was unavailable."
            wait = max(1, math.ceil(row["until"] - time.time()))
            unit = "second" if wait == 1 else "seconds"
            raise ValueError(
                f"{reason} Tried {row['attempt']} times. Retry in {wait} {unit}."
            )
        else:
            return row["body"]
    return cached(target, redirects + 1)


def retry_after(value):
    try:
        return max(0, int(value))
    except ValueError:
        try:
            return max(
                0, email.utils.parsedate_to_datetime(value).timestamp() - time.time()
            )
        except (ValueError, TypeError, OverflowError):
            return 0


def failure_reason(exc, stage):
    # Keep server response bodies, URLs and raw connection details out of the UI.
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        try:
            phrase = HTTPStatus(code).phrase
        except ValueError:
            phrase = "Request failed"
        return f"HTTP {code} {phrase}."
    if isinstance(exc, httpx.ConnectTimeout):
        return f"The connection timed out after {TIMEOUT} seconds."
    if isinstance(exc, httpx.TimeoutException):
        return f"The request timed out after {TIMEOUT} seconds."
    if isinstance(exc, httpx.ConnectError):
        cause = exc
        while cause.__cause__ is not None:
            cause = cause.__cause__
        if isinstance(cause, socket.gaierror):
            return "DNS lookup failed for the server."
        if isinstance(cause, ssl.SSLCertVerificationError):
            return "BookSync could not verify the server’s TLS certificate."
        if isinstance(cause, ConnectionRefusedError):
            return "The server refused the connection."
        return "BookSync could not connect to the server."
    if isinstance(exc, httpx.RequestError):
        return f"The network request failed ({type(exc).__name__})."
    if stage == "redirect":
        return "BookSync blocked an invalid or unsupported redirect."
    if stage == "image":
        if str(exc) == "Image exceeds 40 megapixels":
            return "The image exceeds the 40 megapixel limit."
        return "The server returned an unreadable or unsupported image."
    if stage == "json":
        return "The server returned invalid metadata."
    return f"The request failed ({type(exc).__name__})."


def tick():
    now = time.time()
    if s.setting("next_request", 0) > now:
        return
    with s.db() as c:
        row = c.execute(
            "select * from requests where status='pending' and until<=? order by rowid limit 1",
            (now,),
        ).fetchone()
    if not row:
        return
    url = row["url"]
    delay = 1.1
    if url.startswith(COVERS + "/b/isbn"):
        # ISBN-keyed covers have a separate 100 requests per five minutes limit.
        delay = 3.1
    attempt = row["attempt"] + 1
    status, body, until = "done", b"", now + TTL
    s.put("next_request", now + delay)
    error = None
    stage = "request"
    try:
        response = httpx.get(
            url,
            headers={
                "User-Agent": (
                    "BookSync/1.0 " + os.getenv("BOOKSYNC_CONTACT", "")
                ).strip()
            },
            timeout=TIMEOUT,
        )
        delay = max(delay, retry_after(response.headers.get("Retry-After", "")))
        if response.is_redirect:
            stage = "redirect"
            target = urljoin(url, response.headers["location"])
            parsed = urlsplit(target)
            if (
                parsed.scheme != "https"
                or parsed.hostname
                not in {
                    "openlibrary.org",
                    "covers.openlibrary.org",
                    "archive.org",
                    "www.archive.org",
                }
                or target == url
            ):
                raise ValueError("Unsupported redirect")
            status, body = "redirect", target.encode()
        elif response.status_code != 404:
            response.raise_for_status()
            body = response.content
            if urlsplit(url).path.endswith(".json"):
                stage = "json"
                json.loads(body)
            else:
                stage = "image"
                image(body, (64, 64))
    except Exception as exc:
        error = failure_reason(exc, stage)
        body = None
        status = "pending" if attempt < 4 else "failed"
        until = time.time() + max(delay, 2**attempt if attempt < 4 else 60)
    s.put("next_request", time.time() + delay)
    with s.db() as c:
        c.execute(
            "update requests set status=?,body=?,until=?,attempt=?,error=? where url=?",
            (status, body, until, attempt, error, url),
        )


def search(title, author="", page=1):
    title, author = title.strip(), author.strip()
    if not title or page < 1:
        raise ValueError("Enter a title to search")
    params = {"title": title}
    if author and author.casefold() != "unknown":
        params["author"] = author
    params.update(
        language="eng",
        fields="key,title,author_name,edition_count,language",
        limit=10,
        page=page,
    )
    data = cached(f"{BASE}/search.json?{urlencode(params)}")
    if data is None:
        return {"pending": True}
    result = json.loads(data or b"{}")
    works = []
    for work in result.get("docs", []):
        key = work.get("key", "").split("/")[-1]
        if re.fullmatch(r"OL[0-9]+W", key) and has_english(languages(work)):
            works.append(
                dict(
                    id=key,
                    title=work.get("title", title),
                    author=", ".join(work.get("author_name", [])),
                    count=work.get("edition_count"),
                )
            )
    total = result.get("numFound", result.get("num_found", 0))
    return dict(works=works, more=page * 10 < total)


def edition_isbn(item):
    for key in ("isbn_13", "isbn_10"):
        for value in item.get(key) or []:
            if isinstance(value, str) and (code := isbn(value)):
                return code
    return ""


def languages(item):
    values = item.get("languages") or item.get("language") or []
    if not isinstance(values, list):
        values = [values]
    tags = []
    for value in values:
        if isinstance(value, dict):
            value = value.get("key") or value.get("name")
        if isinstance(value, str):
            tag = value.rstrip("/").split("/")[-1].strip()
            tags.append(re.sub(r"^english(?=[_-])", "en", tag, flags=re.I))
    return language(", ".join(tags))


def has_english(tags):
    return any(tag == "en" or tag.startswith("en-") for tag in tags.split(", "))


def cover_id(item):
    return next((i for i in item.get("covers") or [] if type(i) is int and i > 0), None)


def editions(work, page=1):
    if not re.fullmatch(r"OL[0-9]+W", work) or page < 1:
        raise ValueError("Invalid Open Library work or page")
    # Later batches can still outrank any edition without a listed cover.
    # Stop once the requested page is full of covers and a next result is known.
    end = page * 20
    covered, other = [], []
    offset = 0
    while True:
        data = cached(f"{BASE}/works/{work}/editions.json?limit=100&offset={offset}")
        if data is None:
            return {"pending": True}
        result = json.loads(data or b"{}")
        entries = result.get("entries", [])
        for entry in entries:
            key = entry.get("key", "").split("/")[-1]
            tags = languages(entry)
            if not re.fullmatch(r"OL[0-9]+M", key) or not has_english(tags):
                continue
            has_cover = cover_id(entry) is not None
            bucket = covered if has_cover else other
            bucket.append(
                dict(
                    id=key,
                    title=entry.get("title", ""),
                    isbn=edition_isbn(entry),
                    publisher=", ".join(entry.get("publishers") or []),
                    date=publication_date(entry.get("publish_date")),
                    language=tags,
                    format=entry.get("physical_format", ""),
                    has_cover=has_cover,
                )
            )
        offset += len(entries)
        if not entries or offset >= result.get("size", 0):
            break
        if len(covered) >= end and len(covered) + len(other) > end:
            break
    options = covered + other
    return dict(editions=options[end - 20 : end], more=len(options) > end)


def lookup(raw):
    # Keep an explicit edition ID through preview, cover retrieval and save.
    edition = re.fullmatch(r"OL[0-9]+M", raw)
    code = isbn(raw)
    if edition:
        url = f"{BASE}/books/{raw}.json"
    elif code:
        url = f"{BASE}/isbn/{code}.json"
    else:
        raise ValueError("Enter a valid ISBN-10 or ISBN-13")
    data = cached(url)
    if data is None:
        return {"pending": True}
    if not data:
        raise ValueError("No Open Library record found for this book")
    item = json.loads(data)
    if edition:
        code = edition_isbn(item)
    authors = []
    for entry in item.get("authors", [])[:8]:
        key = entry.get("author", entry).get("key", "")
        if re.fullmatch(r"/authors/OL\d+A", key):
            author = cached(BASE + key + ".json")
            if author is None:
                return {"pending": True}
            if author:
                authors.append(json.loads(author).get("name", ""))
    desc = item.get("description", "")
    fields = dict(
        title=item.get("title", ""),
        isbn=code,
        author=", ".join(authors),
        publisher=", ".join(item.get("publishers", [])),
        date=publication_date(item.get("publish_date")),
        description=desc.get("value", "") if isinstance(desc, dict) else desc,
        language=languages(item),
    )
    cid = cover_id(item)
    cover = (
        f"{COVERS}/b/id/{cid}-L.jpg?default=false"
        if cid
        else f"{COVERS}/b/isbn/{code}-L.jpg?default=false"
    )
    if not cid and not code:
        cover = ""
    cover_error = None
    try:
        pic = cached(cover) if cover else b""
        cover_status = "available" if pic else "missing"
    except ValueError as exc:
        cover_error = str(exc)
        pic = b""
        cover_status = "failed"
    if pic is None:
        return {"pending": True}
    return dict(
        fields={k: v for k, v in fields.items() if v},
        url=url,
        cover=cover if pic else "",
        cover_status=cover_status,
        cover_error=cover_error,
    )
