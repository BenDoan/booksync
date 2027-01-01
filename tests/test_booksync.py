import io
import json
import os
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape

import httpx
from ebooklib import epub
from fastapi.testclient import TestClient
from lxml import etree
from PIL import Image

from booksync import crossink, metadata, sync
from booksync import store as s
from booksync.app import app
from booksync.epub import Book, isbn
from booksync.normalize import language, publication_date, suggested_title
from tests.mock_reader import HOST, MockReader


def fixture(title="Island", author="Zoë", body="Hello reader", large=False):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr(
            "META-INF/container.xml",
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="O/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        z.writestr(
            "O/content.opf",
            f"""<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="uid" version="3.0">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="uid">test</dc:identifier><dc:title>{escape(title)}</dc:title><dc:creator>{escape(author)}</dc:creator><dc:language>en</dc:language></metadata>
<manifest><item id="c" href="chapter.xhtml" media-type="application/xhtml+xml"/><item id="pic" href="cover.png" media-type="image/png" properties="cover-image"/><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/></manifest>
<spine><itemref idref="c"/></spine></package>""",
        )
        z.writestr(
            "O/nav.xhtml",
            '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>Contents</title></head><body><nav epub:type="toc"><ol><li><a href="chapter.xhtml">Chapter</a></li></ol></nav></body></html>',
        )
        z.writestr(
            "O/chapter.xhtml",
            f'<html xmlns="http://www.w3.org/1999/xhtml"><body><h1>{escape(title)}</h1><p onclick="bad()">{body}</p><script>bad()</script><img src="https://example.com/x"/><img src="cover.png"/></body></html>',
        )
        pic = io.BytesIO()
        Image.new("RGBA", (900, 1200), (23, 89, 98, 128)).save(pic, "PNG")
        z.writestr("O/cover.png", pic.getvalue())
        if large:
            z.writestr("O/files.bin", os.urandom(150000))
    return out.getvalue()


class Storage(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.enterContext(patch.object(s, "ROOT", Path(root.name)))
        s.init()

    def test_search_and_edition_lookup(self):
        with patch.object(metadata, "cached") as cache:
            cache.return_value = None
            self.assertEqual(metadata.search("A & B", "J. Doe"), {"pending": True})
            url = cache.call_args.args[0]
            self.assertIn("title=A+%26+B&author=J.+Doe", url)
            self.assertIn("language=eng", url)
            cache.return_value = json.dumps(
                {
                    "numFound": 11,
                    "docs": [
                        {
                            "key": "/works/OL1W",
                            "title": "A & B",
                            "author_name": ["J. Doe"],
                            "edition_count": 2,
                            "language": ["fre", "eng"],
                        },
                        {"key": "/works/OL2W", "language": ["spa"]},
                    ],
                }
            )
            result = metadata.search("A & B", "Unknown")
            self.assertNotIn("author=", cache.call_args.args[0])
            self.assertTrue(result["more"])
            self.assertEqual([w["id"] for w in result["works"]], ["OL1W"])
            entries = [
                {
                    "key": "/books/OL2M",
                    "title": "Older edition",
                    "languages": ["English"],
                },
                {
                    "key": "/books/OL3M",
                    "isbn_10": ["0-306-40615-2"],
                    "languages": [{"key": "/languages/eng"}],
                    "publish_date": "March 7, 1995",
                },
            ]
            cache.return_value = json.dumps({"entries": entries, "size": len(entries)})
            result = metadata.editions("OL1W")
            self.assertTrue(
                cache.call_args.args[0].endswith(
                    "/works/OL1W/editions.json?limit=100&offset=0"
                )
            )
            self.assertFalse(result["more"])
            self.assertEqual(
                [e["isbn"] for e in result["editions"]], ["", "9780306406157"]
            )
            self.assertEqual(result["editions"][1]["language"], "en")
            self.assertEqual(result["editions"][1]["date"], "1995-03-07")
            cache.return_value = json.dumps(entries[0])
            match = metadata.lookup("OL2M")
            self.assertEqual(
                match["fields"], {"title": "Older edition", "language": "en"}
            )
            self.assertTrue(match["url"].endswith("/books/OL2M.json"))
            with self.assertRaises(ValueError):
                metadata.editions("OL2M")

    def test_english_editions(self):
        variants = [
            {"key": "/languages/eng"},
            "en",
            "ENGLISH",
            "EN_us",
            "eng-GB",
            {"name": "English"},
            "English-AU",
            "fr",
            "enm",
            "unknown",
            "",
        ]
        entries = [
            {"key": f"/books/OL{i}M", "languages": [v]} for i, v in enumerate(variants)
        ]
        entries.append({"key": "/books/OL99M"})
        with patch.object(metadata, "cached") as cache:
            cache.return_value = json.dumps({"entries": entries, "size": len(entries)})
            result = metadata.editions("OL1W")
            self.assertEqual(
                [e["language"] for e in result["editions"]],
                ["en", "en", "en", "en-US", "en-GB", "en", "en-AU"],
            )
            cache.return_value = json.dumps(
                {"entries": entries[7:], "size": len(entries[7:])}
            )
            self.assertEqual(metadata.editions("OL1W"), {"editions": [], "more": False})
            cache.return_value = json.dumps({"language": "fr", "title": "Exemple"})
            self.assertEqual(
                metadata.lookup("9780141439518")["fields"]["language"], "fr"
            )

    def test_cover_priority_across_pages(self):
        entries = [
            {"key": f"/books/OL{i}M", "language": "en", "covers": [-1, 0]}
            for i in range(102)
        ]
        entries[1]["covers"] = [23]
        entries[100]["covers"] = [-1, 35]
        entries[101].update(language="fr", covers=[54])
        batches = [
            json.dumps({"entries": part, "size": len(entries)})
            for part in (entries[:100], entries[100:])
        ]
        with patch.object(metadata, "cached", side_effect=batches * 2) as cache:
            first = metadata.editions("OL1W")
            self.assertTrue(first["more"])
            self.assertTrue(cache.call_args.args[0].endswith("offset=100"))
            second = metadata.editions("OL1W", 2)
            results = first["editions"] + second["editions"]
            expected = [1, 100, 0, *range(2, 39)]
            self.assertEqual([e["id"] for e in results], [f"OL{i}M" for i in expected])
            self.assertEqual(
                [e["has_cover"] for e in results], [True] * 2 + [False] * 38
            )
        for entry in entries[:20]:
            entry["covers"] = [23]
        with patch.object(
            metadata,
            "cached",
            return_value=json.dumps({"entries": entries[:100], "size": 102}),
        ) as cache:
            self.assertTrue(metadata.editions("OL1W")["more"])
            cache.assert_called_once()

    def test_cover_lookup_status(self):
        record = json.dumps({"title": "Island", "covers": [42]})
        for response, status in [
            (b"", "missing"),
            (ValueError("Offline"), "failed"),
            (b"image", "available"),
        ]:
            with patch.object(metadata, "cached", side_effect=[record, response]):
                match = metadata.lookup("OL2M")
                self.assertEqual(match["cover_status"], status)
                self.assertEqual(bool(match["cover"]), status == "available")

    def test_archive_cover_redirect(self):
        source = metadata.COVERS + "/b/id/42-L.jpg"
        target = "https://ia801234.us.archive.org/private-path?signature=secret"
        image = Book(fixture()).cover()
        self.assertIsNone(metadata.cached(source))
        with (
            patch.object(
                metadata.httpx,
                "get",
                side_effect=[
                    httpx.Response(302, headers={"Location": target}),
                    httpx.Response(
                        200, content=image, request=httpx.Request("GET", target)
                    ),
                ],
            ) as get,
            self.assertLogs(metadata.log, level="DEBUG") as logs,
        ):
            metadata.tick()
            self.assertIsNone(metadata.cached(source))
            metadata.tick()
            self.assertEqual(get.call_count, 1)
            s.put("next_request", 0)
            metadata.tick()
            self.assertEqual(get.call_args.args[0], target)
            self.assertEqual(metadata.cached(source), image)
        output = " ".join(logs.output)
        self.assertIn("redirect allowed", output)
        self.assertIn("target=ia801234.us.archive.org", output)
        self.assertIn("status=200", output)
        self.assertNotIn("secret", output)
        self.assertNotIn("private-path", output)

    def test_blocked_redirect_logging(self):
        source = metadata.COVERS + "/b/id/42-L.jpg"
        for location in [
            "http://ia.archive.org/",
            "https://badarchive.org/",
            "https://archive.org.example.com/",
            "https://archive.org:8080/",
            "https://user:pass@archive.org/",
            source + "#loop",
            None,
        ]:
            with (
                self.subTest(location=location),
                self.assertRaises(metadata.BlockedRedirect),
            ):
                metadata.redirect_target(source, location)
        self.assertEqual(
            metadata.redirect_target(source, "/other"), metadata.COVERS + "/other"
        )
        self.assertIsNone(metadata.cached(source))
        response = httpx.Response(
            302, headers={"Location": "https://untrusted.example/path?token=secret"}
        )
        with (
            patch.object(metadata.httpx, "get", return_value=response),
            self.assertLogs(metadata.log) as logs,
        ):
            metadata.tick()
        message = " ".join(logs.output)
        for detail in [
            "untrusted.example",
            "untrusted hostname",
            "status=302",
            "attempt=1/4",
            "retry_in=",
        ]:
            self.assertIn(detail, message)
        self.assertNotIn("secret", message)
        with s.db() as c:
            self.assertEqual(
                c.execute("select count(*) from requests").fetchone()[0], 1
            )

    def test_cover_failure_details(self):
        refused = httpx.ConnectError("private connection details")
        refused.__cause__ = ConnectionRefusedError()
        url = metadata.COVERS + "/b/id/42-L.jpg?default=false"
        request = httpx.Request("GET", url)
        with patch.object(metadata.httpx, "get") as get:
            get.return_value = httpx.Response(
                200, json={"title": "Island", "covers": [42]}, request=request
            )
            metadata.lookup("OL2M")
            metadata.tick()
            for response, reason in [
                (
                    httpx.Response(
                        429, headers={"Retry-After": "120"}, request=request
                    ),
                    "HTTP 429 Too Many Requests",
                ),
                (httpx.Response(503, request=request), "HTTP 503 Service Unavailable"),
                (httpx.ReadTimeout("private connection details"), "timed out"),
                (refused, "refused the connection"),
                (
                    httpx.Response(
                        200, content=b"private connection details", request=request
                    ),
                    "unreadable",
                ),
                (
                    httpx.Response(
                        302,
                        headers={"Location": "https://invalid.example/"},
                        request=request,
                    ),
                    "redirect to invalid.example",
                ),
            ]:
                with self.subTest(reason=reason):
                    get.side_effect = [response] * 4
                    for attempt in range(4):
                        self.assertEqual(metadata.lookup("OL2M"), {"pending": True})
                        s.put("next_request", 0)
                        with s.db() as c:
                            c.execute("update requests set until=0 where url=?", (url,))
                        metadata.tick()
                    result = metadata.lookup("OL2M")
                    self.assertEqual(result["cover_status"], "failed")
                    self.assertIn(reason, result["cover_error"])
                    self.assertIn("Tried 4 times", result["cover_error"])
                    self.assertNotIn("private", result["cover_error"])
                    self.assertEqual(result["fields"]["title"], "Island")
                    with s.db() as c:
                        c.execute("update requests set until=0 where url=?", (url,))
            get.side_effect = None
            get.return_value = httpx.Response(404, request=request)
            self.assertEqual(metadata.lookup("OL2M"), {"pending": True})
            s.put("next_request", 0)
            metadata.tick()
            result = metadata.lookup("OL2M")
            self.assertEqual(result["cover_status"], "missing")
            self.assertIsNone(result["cover_error"])

    def test_public_origin_behind_proxy(self):
        origin = "https://demo.example.org"
        headers = {"origin": origin, "host": "internal:3000"}
        with (
            patch.dict(os.environ, BOOKSYNC_PUBLIC_ORIGIN=origin),
            TestClient(app) as client,
        ):
            self.assertEqual(client.get("/api/books", headers=headers).status_code, 200)
            self.assertEqual(
                client.post("/api/retry", headers=headers).status_code, 200
            )
            for other in [origin + ".invalid", "http://demo.example.org", "null"]:
                spoofed = dict(headers, origin=other, **{"x-forwarded-host": other})
                self.assertEqual(
                    client.post("/api/retry", headers=spoofed).status_code, 403
                )

    def test_reader_edits_and_health(self):
        with TestClient(app) as api:

            def upload(data):
                return api.post(
                    "/api/books", files={"file": ("item.epub", data)}
                ).json()

            book = upload(fixture())
            url = "/api/books/" + book["id"]
            chapter = api.get(url + "/chapter/0").json()["html"]
            self.assertIn("Hello reader", chapter)
            for word in ("script", "bad()", "example.com", "onclick"):
                self.assertNotIn(word, chapter)
            self.assertIn("data:image/png", chapter)
            updated = api.patch(
                url,
                json={
                    "fields": {"title": "New / Name", "isbn": "0-441-17271-7"},
                    "hash": book["hash"],
                },
            ).json()
            self.assertEqual(updated["isbn"], "9780441172719")
            self.assertFalse((s.ROOT / book["path"]).exists())
            self.assertIn("New _ Name", updated["path"])
            self.assertEqual(api.get("/api/books?q=New").json()["total"], 1)
            independent = epub.read_epub(io.BytesIO(api.get(url + "/file").content))
            self.assertEqual(
                independent.get_metadata("DC", "title")[0][0], "New / Name"
            )
            self.assertTrue(
                any(
                    r["previous"] == "Island" and r["source"] == "Manual"
                    for r in updated["history"]
                )
            )
            self.assertTrue(upload(b"broken")["invalid"])
            self.assertEqual(api.get("/api/health").json()["invalid"], 1)
            self.assertEqual(api.get("/api/books?scope=invalid").json()["total"], 1)
            self.assertEqual(
                api.get(
                    "/api/books", headers={"Origin": "https://untrusted.example"}
                ).status_code,
                403,
            )

    def test_publication_metadata(self):
        for value, expected in [
            ("2020-02-29T23:00:00-07:00", "2020-02-29"),
            ("Feb. 29th, 2020", "2020-02-29"),
            ("7 September 1985", "1985-09-07"),
            ("Sept. 1985", "1985-09"),
            ("2024/3/1", "2024-03-01"),
            ("1985", "1985"),
            ("February 29, 2021", "February 29, 2021"),
            ("03/04/2000", "03/04/2000"),
        ]:
            self.assertEqual(publication_date(value), expected)
        self.assertEqual(
            language("EN, eng; English, fre, ger, zh_Hant_tw, pt-br"),
            "en, fr, de, zh-Hant-TW, pt-BR",
        )
        self.assertEqual(language("Unlisted"), "Unlisted")
        data = fixture()
        # Simulate a library indexed before normalization.
        id = s.ingest(data, "book")
        with s.db() as c:
            c.execute("update books set date='May 2005', language='eng'")
            c.execute("update history set value='eng' where field='language'")
        info = s.detail(id)
        self.assertEqual(info["date"], "2005-05")
        self.assertEqual(info["language"], "en")
        self.assertEqual(
            next(e["value"] for e in info["history"] if e["field"] == "language"), "en"
        )
        with TestClient(app) as api:
            info = api.patch(
                "/api/books/" + id,
                json={
                    "hash": info["hash"],
                    "fields": {"date": "May 6, 2006", "language": "French, en_us, fra"},
                },
            ).json()
        self.assertEqual(info["language"], "fr, en-US")
        saved = Book((s.ROOT / info["path"]).read_bytes())
        self.assertEqual([n.text for n in saved.nodes["language"]], ["fr", "en-US"])
        self.assertEqual(saved.nodes["date"][0].text, "2006-05-06")
        self.assertEqual(
            Book(saved.rewrite({"language": "eng"})).fields["language"], "en"
        )

    def test_genres_and_read_status(self):
        data = Book(fixture()).rewrite(
            {"genres": "Travel; Fiction, historical; TRAVEL"}
        )
        id = s.ingest(data, "test")
        other = s.ingest(fixture("Second"), "other")
        with TestClient(app) as api:
            self.assertEqual(
                api.get("/api/genres").json(), ["Historical Fiction", "Travel"]
            )
            self.assertEqual(s.listing(genre="fiction")["total"], 0)
            self.assertEqual(s.listing(genre="travel", status="unread")["total"], 1)
            self.assertEqual(s.listing(status="read")["total"], 0)
            api.post(
                "/api/reading-status", json={"ids": [id, other], "read": True}
            ).raise_for_status()
            self.assertEqual(s.listing(status="read")["total"], 2)
            self.assertEqual(s.get(id)["hash"], sync.digest(data))
            self.assertEqual(
                api.get("/api/books?q=Island&genre=travel&status=read").json()["total"],
                1,
            )
            result = (
                api.patch(
                    "/api/books/" + id,
                    json={
                        "hash": s.get(id)["hash"],
                        "fields": {"genres": "Memoir; Outdoors"},
                    },
                )
                .raise_for_status()
                .json()
            )
            self.assertTrue(result["has_read"])
            path = s.ROOT / result["path"]
            self.assertEqual(
                Book(path.read_bytes()).fields["genres"], "Memoir; Outdoors"
            )
            self.assertEqual(s.genre_options(), ["Memoir", "Outdoors"])
            self.assertEqual(
                api.post(
                    "/api/reading-status", json={"ids": [id, "missing"], "read": False}
                ).status_code,
                400,
            )
            self.assertTrue(s.get(id)["has_read"])
            api.patch(
                "/api/books/" + id,
                json={"hash": result["hash"], "fields": {"genres": ""}},
            ).raise_for_status()
            self.assertFalse(Book(path.read_bytes()).nodes["genres"])
        s.init()
        self.assertEqual(s.listing(status="read")["total"], 2)

    def test_full_title_list(self):
        with TestClient(app) as api:
            self.assertEqual(api.get("/api/book-titles").json(), [])
        titles = ["zebra", "Apple", "Apple", "Été", "Two\nlines"] + [
            f"Book {i}" for i in range(49)
        ]
        with s.db() as c:
            c.executemany("insert into books(id,title) values (?,?)", enumerate(titles))
        with TestClient(app) as api:
            result = api.get("/api/book-titles").raise_for_status().json()
        self.assertEqual(
            result, sorted([t.replace("\n", " ") for t in titles], key=str.casefold)
        )

    def test_starred_books(self):
        first = s.ingest(fixture("First"), "first")
        second = s.ingest(fixture("Second"), "second")
        s.convert(first)
        before = s.get(first)
        path = s.ROOT / before["path"]
        original = path.read_bytes()
        with TestClient(app) as api:
            self.assertEqual(s.listing(starred=True)["total"], 0)
            api.post(
                "/api/starred", json={"ids": [first, second], "starred": True}
            ).raise_for_status()
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(s.get(first)["copy"], before["copy"])
            self.assertEqual(s.listing(starred=True)["total"], 2)
            for ids, value in [
                ([first, "missing"], False),
                ([first], "false"),
                ([], False),
            ]:
                self.assertEqual(
                    api.post(
                        "/api/starred", json={"ids": ids, "starred": value}
                    ).status_code,
                    400,
                )
            self.assertTrue(s.get(first)["starred"])
            api.post(
                "/api/starred", json={"ids": [second], "starred": False}
            ).raise_for_status()
            api.patch(
                "/api/books/" + first,
                json={"hash": before["hash"], "fields": {"genres": "Travel"}},
            ).raise_for_status()
            result = api.get(
                "/api/books?starred=true&q=First&status=unread&genre=Travel"
            ).json()
            self.assertEqual(result["total"], 1)
            self.assertTrue(result["books"][0]["starred"])
        s.init()
        self.assertEqual(s.listing(starred=True)["total"], 1)
        self.assertTrue(s.detail(first)["starred"])

    def test_genre_backfill(self):
        data = Book(fixture()).rewrite({"genres": "Science; History"})
        id = s.ingest(data, "existing")
        with s.db() as c:
            c.execute("alter table books drop column genres")
            c.execute("alter table books drop column has_read")
            c.execute("alter table books drop column starred")
            c.execute("delete from history where field in ('genres','subjects')")
        s.init()
        s.init()
        b = s.detail(id)
        self.assertFalse(b["has_read"])
        self.assertFalse(b["starred"])
        self.assertEqual(b["genres"], "Science; History")
        self.assertEqual(
            [h["source"] for h in b["history"] if h["field"] == "genres"], ["EPUB"]
        )
        self.assertEqual((s.ROOT / b["path"]).read_bytes(), data)

    def test_title_capitalization(self):
        for original, expected in [
            ("A walk in the park", "A Walk in the Park"),
            ("a tale of two cities", "A Tale of Two Cities"),
            ("THE CAT IN THE HAT", "The Cat in the Hat"),
            ("Don’t panic: a guide to NASA", "Don’t Panic: A Guide to NASA"),
            ("The state-of-the-art iPhone", "The State-of-the-Art iPhone"),
            ("The Rise of McDonald’s", None),
            ("To Be or Not to Be", None),
            ("The Soul Of A New Machine", None),
            ("The Soul of a New Machine", None),
            ("The Soul Of A new Machine", "The Soul Of A New Machine"),
            ("1984", None),
        ]:
            with self.subTest(title=original):
                self.assertEqual(suggested_title(original, "eng"), expected)
        self.assertIsNone(suggested_title("Le petit prince", "fr"))
        self.assertEqual(suggested_title("a walk", ""), "A Walk")
        id = s.ingest(fixture("A walk in the park"), "test.epub")
        s.ingest(fixture("The Lord of the Rings"), "proper.epub")
        s.ingest(fixture("The Soul Of A New Machine"), "capitalized.epub")
        s.ingest(b"broken", "a bad file.epub")
        self.assertEqual(s.health()["capitalization"], 1)
        self.assertEqual(s.listing("park", "capitalization")["books"][0]["id"], id)
        detail = s.detail(id)
        self.assertEqual(detail["suggested_title"], "A Walk in the Park")
        with TestClient(app) as api:
            response = api.patch(
                "/api/books/" + id,
                json={
                    "fields": {"title": detail["suggested_title"]},
                    "hash": detail["hash"],
                },
            )
            self.assertIsNone(response.raise_for_status().json()["suggested_title"])
        self.assertEqual(s.health()["capitalization"], 0)

    def test_largest_books(self):
        records = []
        for i in range(11):
            data = fixture(str(i), body="word " * (100 * i))
            records.append((s.ingest(data, "sample.epub"), len(data)))
        (s.ROOT / "copies" / "large.epub").write_bytes(b"x" * 100000)
        with TestClient(app) as api:
            largest = (
                api.get("/api/health/storage").raise_for_status().json()["largest"]
            )
            self.assertEqual(
                [(b["id"], b["file_size"]) for b in largest], records[::-1][:10]
            )
            book = api.get("/api/books/" + records[-1][0]).raise_for_status().json()
            self.assertEqual(book["file_size"], largest[0]["file_size"])

    def test_disk_usage(self):
        folder = s.ROOT / "library"
        book = folder / "book.epub"
        book.write_bytes(b"x" * 12345)
        (folder / "same.epub").hardlink_to(book)
        (folder / "outside").symlink_to(s.ROOT.parent, target_is_directory=True)
        with TestClient(app) as client:
            usage = client.get("/api/health/storage").raise_for_status().json()
        expected = sum(
            p.lstat().st_blocks * 512 for p in [folder, book, folder / "outside"]
        )
        self.assertEqual(usage["library"], expected)
        self.assertEqual(usage.pop("largest"), [])
        self.assertEqual(usage.pop("total"), sum(usage.values()))
        self.assertGreater(usage["other"], 0)

    def test_replace_cover_with_manifest_comments(self):
        book = Book(fixture())
        book.manifest.insert(0, etree.Comment("illustrations"))
        data = book.rewrite({"date": "1984"})
        book_id = s.ingest(data, "comments.epub")
        jpeg = io.BytesIO()
        Image.new("RGB", (100, 150)).save(jpeg, "JPEG")
        fields = {"isbn": "9782830216080", "date": "1985"}
        match = {
            "fields": fields,
            "cover": "https://covers.openlibrary.org/b/id/1-L.jpg",
            "url": "https://openlibrary.org/books/OL12609748M.json",
        }
        with (
            patch.object(metadata, "lookup", return_value=match),
            patch.object(metadata, "cached", return_value=jpeg.getvalue()),
            TestClient(app) as api,
        ):
            response = api.patch(
                f"/api/books/{book_id}",
                json={
                    "fields": fields,
                    "code": "OL12609748M",
                    "selected": ["date", "cover", "isbn"],
                    "hash": s.get(book_id)["hash"],
                },
            )
        self.assertEqual(response.status_code, 200)
        saved = Book((s.ROOT / s.get(book_id)["path"]).read_bytes())
        self.assertEqual(saved.fields["date"], "1985")
        self.assertEqual(saved.fields["isbn"], fields["isbn"])
        self.assertEqual(Image.open(io.BytesIO(saved.cover())).format, "JPEG")

    def test_pages_with_chapter_comments(self):
        markup = "<!-- pagebreak --><?editor note?>"
        markers = (
            '<span epub:type="pagebreak"></span><span role="doc-pagebreak"></span>'
        )
        with TestClient(app) as api:
            for body, pages, estimated in [
                (markup + "word " * 500, 3, True),
                (markup + markers, 2, False),
            ]:
                with self.subTest(estimated=estimated):
                    book_id = s.ingest(fixture(body=body), "comments.epub")
                    response = api.get(f"/api/books/{book_id}/pages")
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(
                        response.json(), dict(pages=pages, estimated=estimated)
                    )

    def test_page_sort(self):
        short = s.ingest(fixture("Short"), "short")
        long = s.ingest(fixture("Long", body="word " * 500), "long")
        marked = s.ingest(
            fixture(
                "Marked",
                body='<span role="doc-pagebreak"/>One<span role="doc-pagebreak"/>Two',
            ),
            "marked",
        )
        unknown = s.ingest(b"invalid", "invalid")
        self.assertEqual(s.listing(sort="pages")["pages_pending"], 3)
        s.index_pages(threading.Event())
        rows = s.listing(sort="pages")
        self.assertEqual(rows["pages_pending"], 0)
        self.assertEqual(
            [b["id"] for b in rows["books"]], [short, marked, long, unknown]
        )
        self.assertEqual([b["pages"] for b in rows["books"]], [1, 2, 3, None])
        self.assertFalse(rows["books"][1]["estimated"])
        self.assertTrue(rows["books"][2]["estimated"])
        self.assertEqual(
            [b["id"] for b in s.listing(sort="pages_desc")["books"]],
            [long, marked, short, unknown],
        )
        with patch.object(s, "pagination", side_effect=AssertionError) as count:
            s.index_pages(threading.Event())
            count.assert_not_called()

    def test_page_sort_failure(self):
        book = s.ingest(fixture(), "a")
        with (
            patch.object(s, "pagination", side_effect=OSError),
            self.assertLogs(level="ERROR"),
        ):
            s.index_pages(threading.Event())
        self.assertEqual(s.listing(sort="pages")["pages_pending"], 0)
        self.assertIsNone(s.listing(sort="pages")["books"][0]["pages"])
        self.assertEqual(s.pagination(book)["pages"], 1)
        self.assertEqual(s.listing(sort="pages")["books"][0]["pages"], 1)

    def test_pages_and_date(self):
        data = Book(fixture(body="word " * 500)).rewrite(
            {"date": "2025-01-02T23:00:00-07:00"}
        )
        id = s.ingest(data, "example")
        self.assertEqual(s.detail(id)["date"], "2025-01-02")
        self.assertEqual(s.pagination(id), dict(pages=3, estimated=True))
        with patch.object(s, "Book", side_effect=AssertionError):
            self.assertEqual(s.pagination(id)["pages"], 3)
        marked = Book(
            fixture(
                body='<span epub:type="pagebreak"/>One<span role="doc-pagebreak"/>Two'
            )
        )
        self.assertEqual(marked.pages(), dict(pages=2, estimated=False))
        with TestClient(app) as api:
            result = api.patch(
                "/api/books/" + id,
                json={
                    "hash": s.get(id)["hash"],
                    "fields": {"date": "1999-01-01T00:01:02Z"},
                },
            )
            self.assertEqual(result.json()["date"], "1999-01-01")
            self.assertEqual(api.get("/api/books/" + id + "/pages").json()["pages"], 3)

    def test_delete_book(self):
        id = s.ingest(fixture(), "book")
        other = s.ingest(fixture("Another"), "other")
        s.convert(id)
        b = s.get(id)
        copy = s.copy_path(b)
        cover = s.ROOT / "covers" / b["cover"]
        with s.db() as c:
            c.execute(
                "insert into jobs(kind,ref,status) values('send:reader',?,'failed')",
                (id,),
            )
        sync.remember("reader", "/Island.epub", 14, b["hash"], id, b["hash"], "match")
        with TestClient(app) as api:
            url = "/api/books/" + id
            self.assertEqual(
                api.request("DELETE", url, json={"hash": "stale"}).status_code, 400
            )
            self.assertTrue((s.ROOT / b["path"]).exists())
            self.assertEqual(
                api.request("DELETE", url, json={"hash": b["hash"]}).status_code, 200
            )
            self.assertFalse(copy.exists())
            self.assertFalse((s.ROOT / b["path"]).exists())
            self.assertTrue(cover.exists())
            self.assertEqual(s.listing("Island")["total"], 0)
            self.assertFalse(sync.records("reader")["/Island.epub"]["book"])
            with s.db() as c:
                self.assertIsNone(
                    c.execute("select 1 from jobs where ref=?", (id,)).fetchone()
                )
                self.assertIsNone(
                    c.execute("select 1 from history where id=?", (id,)).fetchone()
                )
            s.delete_book(other, s.get(other)["hash"])
            self.assertFalse(cover.exists())

    def test_upload_title_author_duplicates(self):
        original = fixture("The Island", "Zoë")
        with TestClient(app) as api:

            def upload(data):
                return (
                    api.post("/api/books", files={"file": ("upload.epub", data)})
                    .raise_for_status()
                    .json()
                )

            first = upload(original)
            self.assertFalse(first["duplicate"])
            for data in (
                original,
                fixture("THE  island", "ZOE\u0308", body="Different text"),
            ):
                match = upload(data)
                self.assertTrue(match["duplicate"])
                self.assertEqual(match["id"], first["id"])
            self.assertEqual(s.listing()["total"], 1)
            self.assertEqual((s.ROOT / first["path"]).read_bytes(), original)
            self.assertFalse(
                upload(fixture("The Island", "Another Author"))["duplicate"]
            )
            self.assertFalse(upload(fixture("Another title", "Zoë"))["duplicate"])
            for body in ("one", "two"):
                self.assertFalse(
                    upload(fixture("The Island", "", body=body))["duplicate"]
                )
            api.patch(
                "/api/books/" + first["id"],
                json={"hash": first["hash"], "fields": {"title": "Renamed"}},
            ).raise_for_status()
            self.assertTrue(upload(fixture("Renamed"))["duplicate"])
            self.assertFalse(upload(original)["duplicate"])

    def test_upload_existing_library(self):
        id = s.ingest(fixture(), "book")
        with s.db() as c:
            c.execute("drop index by_title_author")
            c.execute("alter table books drop column title_author")
        s.init()
        match = s.upload(fixture(body="new edition"), "another.epub")
        self.assertTrue(match["duplicate"])
        self.assertEqual(match["id"], id)

    def test_duplicate_groups(self):
        def add(title, code, body):
            return s.ingest(
                Book(fixture(title, body=body)).rewrite({"isbn": code}), "test"
            )

        a = add("Original", "9780141439518", "a")
        b = add("Island", "9780141439518", "b")
        c = add("ISLAND", "9780141439846", "c")
        d = add("Elsewhere", "9780141439471", "d")
        e = add("Elsewhere", "9780141439471", "e")
        result = s.listing(scope="duplicates", grouped=True)
        self.assertEqual(result["total"], 5)
        groups = {
            frozenset(b["id"] for b in g["books"]): g["reasons"]
            for g in result["groups"]
        }
        self.assertEqual(
            groups,
            {
                frozenset([a, b]): ["ISBN"],
                frozenset([b, c]): ["title and author"],
                frozenset([d, e]): ["ISBN", "title and author"],
            },
        )
        filtered = s.listing("Original", "duplicates", grouped=True)
        self.assertEqual(filtered["group_count"], 1)
        self.assertEqual(
            {book["id"] for book in filtered["groups"][0]["books"]}, {a, b}
        )
        self.assertEqual(s.listing("Original", "duplicates")["total"], 1)

    def test_balance_and_collisions(self):
        data = fixture()
        id = s.ingest(data, "x")
        self.assertEqual(s.ingest(data, "x"), id)
        other = s.ingest(fixture(body="another"), "x")
        self.assertIn(other[:8], s.get(other)["path"])
        self.assertEqual(s.health()["duplicates"], 2)
        s.convert(id)
        b = s.get(id)
        optimized = Book(s.copy_path(b).read_bytes())
        im = Image.open(io.BytesIO(optimized.cover()))
        self.assertEqual(
            (im.size, im.mode, im.getpixel((0, 0))[1]), ((480, 640), "LA", 128)
        )
        self.assertEqual((s.ROOT / b["path"]).read_bytes(), data)
        self.assertEqual(isbn("9780441172710"), "")

    def test_many(self):
        with s.db() as c:
            c.executemany(
                "insert into books(id,title,author,invalid,added) values(?,?,?,'',?)",
                [(str(i), "Collection " + str(i), "Author", i) for i in range(3500)],
            )
            c.execute(
                "insert into search select id,title,author,isbn,publisher from books"
            )
        self.assertEqual(s.listing("Collection", page=70)["total"], 3500)
        self.assertEqual(len(s.listing("Collection", page=70)["books"]), 48)
        self.assertEqual(len(sync.preview()["groups"]["missing"]), 3500)

    def test_rate_limit_and_cache(self):
        code = "9780441172719"

        def response(url, **kwargs):
            req = httpx.Request("GET", url)
            if "covers." in url:
                return httpx.Response(200, content=Book(fixture()).cover(), request=req)
            if "authors" in url:
                return httpx.Response(200, json={"name": "Herbert"}, request=req)
            return httpx.Response(
                200,
                json={
                    "title": "Dune",
                    "authors": [{"key": "/authors/OL123A"}],
                    "subjects": ["Science fiction", "Adventure"],
                },
                request=req,
            )

        with patch("booksync.metadata.httpx.get", side_effect=response) as http:
            for _ in range(3):
                metadata.lookup(code)
            metadata.tick()
            metadata.lookup(code)
            metadata.tick()
            self.assertEqual(http.call_count, 1)
            for _ in range(2):
                s.put("next_request", 0)
                metadata.tick()
                result = metadata.lookup(code)
            self.assertEqual(result["fields"]["author"], "Herbert")
            self.assertEqual(result["fields"]["genres"], "Science Fiction; Adventure")
            self.assertTrue(result["cover"])
            self.assertGreater(s.setting("next_request"), time.time() + 2)
            self.assertEqual(result, metadata.lookup(code))
            self.assertEqual(http.call_count, 3)
            with TestClient(app) as api:
                id = s.ingest(fixture(), "a")
                b = api.patch(
                    "/api/books/" + id,
                    json=dict(
                        fields={"title": "Dune"},
                        selected=["title", "cover"],
                        hash=s.get(id)["hash"],
                        code=code,
                    ),
                ).json()
                self.assertTrue(
                    any(
                        h["field"] == "title" and h["source"] == "Open Library"
                        for h in b["history"]
                    )
                )

    def test_retry_after(self):
        metadata.lookup("9780441172719")
        with patch(
            "booksync.metadata.httpx.get",
            return_value=httpx.Response(
                429,
                headers={"Retry-After": "60"},
                request=httpx.Request("GET", "https://openlibrary.org"),
            ),
        ):
            metadata.tick()
        self.assertGreater(s.setting("next_request"), time.time() + 58)
        self.assertEqual(metadata.lookup("9780441172719"), {"pending": True})


class ReaderTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.enterContext(patch.object(s, "ROOT", Path(root.name)))
        s.init()
        self.reader = MockReader()
        self.addCleanup(self.reader.close)
        self.enterContext(patch.object(sync, "CrossInk", self.reader.client))

    def test_reader_folder_case(self):
        self.reader.files.update({"/BOOKS": None, "/BOOKS/a": None})
        s.ingest(fixture("A title"), "test")
        sync.run_session("scan", HOST)
        with patch.object(crossink.CrossInk, "mkdir", side_effect=AssertionError):
            sync.run_session("send")
            sync.run_session("send")
        self.assertEqual(len(self.reader.uploads), 1)
        self.assertTrue(self.reader.uploads[0].startswith("/BOOKS/a/"))

    def test_reader_mkdir_errors(self):
        dev = self.reader.client()
        self.reader.files["/BOOKS"] = None
        self.assertEqual(dev.mkdir("/", "Books"), "BOOKS")
        with patch.object(dev, "files", return_value={}):
            with self.assertRaisesRegex(ValueError, "missing from the reader listing"):
                dev.mkdir("/", "Books")
        self.reader.files["/BOOKS"] = b"file"
        with self.assertRaisesRegex(ValueError, "file occupies"):
            dev.mkdir("/", "Books")
        with self.assertRaisesRegex(ValueError, "/book .*400.*Invalid folder name"):
            dev.mkdir("/", "book")

    def test_delete_reader_copy(self):
        book = s.ingest(fixture(), "test")
        sync.run_session("scan", HOST)
        sync.run_session("send")
        row = sync.preview()["groups"]["unchanged"][0]
        path = row["path"]
        with TestClient(app) as api:
            payload = {"path": path, "token": row["deleteToken"]}
            api.post("/api/device/delete", json=payload).raise_for_status()
            self.assertEqual(
                api.post("/api/device/delete", json=payload).status_code, 400
            )
            self.assertEqual(api.get("/api/device").json()["scan"]["count"], 0)
        self.assertEqual(self.reader.deletions, [path])
        self.assertNotIn(path, self.reader.files)
        self.assertTrue((s.ROOT / s.get(book)["path"]).is_file())
        missing = sync.preview()["groups"]["missing"][0]
        self.assertEqual(missing["id"], book)
        self.assertNotIn("deleteToken", missing)
        self.assertFalse(self.reader.downloads)

    def test_reader_delete_guards(self):
        r = self.reader
        path = "/A & B + 漢字.EPUB"
        r.files[path] = b"test"
        r.hashes[path] = "a" * 64
        sync.run_session("scan", HOST)
        token = sync.preview()["groups"]["device"][0]["deleteToken"]
        for invalid in ("/", "/other.epub", "/../file.epub", None):
            with self.assertRaises(ValueError):
                sync.delete_reader_book(invalid, token)
        r.model = "X3"
        with self.assertRaisesRegex(ValueError, "Reader changed"):
            sync.delete_reader_book(path, token)
        r.model = "X4 Pro"
        r.hashes[path] = "b" * 64
        with self.assertRaisesRegex(ValueError, "changed"):
            sync.delete_reader_book(path, token)
        r.hashes[path] = "a" * 64
        r.files[path] = None
        with self.assertRaisesRegex(ValueError, "changed"):
            sync.delete_reader_book(path, token)
        r.files[path] = b"test"
        sync.run_session("scan", HOST)
        with self.assertRaisesRegex(ValueError, "inventory changed"):
            sync.delete_reader_book(path, token)
        self.assertFalse(r.deletions)
        sync.review(path, "ignore")
        token = sync.preview()["groups"]["ignored"][0]["deleteToken"]
        r.keep_deleted = True
        with self.assertRaisesRegex(ValueError, "still present"):
            sync.delete_reader_book(path, token)
        self.assertTrue(sync.preview()["groups"]["ignored"])
        r.keep_deleted = False
        sync.delete_reader_book(path, token)
        self.assertFalse(sync.preview()["groups"]["ignored"])
        self.assertFalse(r.files)
        self.assertFalse(r.downloads)

    def test_import_during_reader_poll(self):
        path = "/pending.epub"
        self.reader.files[path] = fixture("Pending")
        sync.run_session("scan", HOST)
        payload = {"path": path, "action": "import"}
        with TestClient(app) as api:
            # A sustained lock must still prevent concurrent reader access.
            with sync.mutex:
                response = api.post("/api/device/review", json=payload)
                self.assertEqual(response.status_code, 409)
                self.assertFalse(self.reader.downloads)

            # A short poll ending while the import waits must not lose the action.
            sync.mutex.acquire()
            release = threading.Timer(0.1, sync.mutex.release)
            release.start()
            try:
                api.post("/api/device/review", json=payload).raise_for_status()
            finally:
                release.join()
            self.assertEqual(self.reader.downloads, [path])
            self.assertEqual(s.listing("Pending")["total"], 1)

    def test_x3_modes(self):
        self.reader.model = "X3"
        self.check_modes((528, 704))

    def test_modes(self):
        self.check_modes((480, 640))

    def check_modes(self, size):
        r = self.reader
        for mode in ("File Transfer", "Calibre Wireless"):
            with self.subTest(mode=mode):
                r.mode = mode
                count = len(r.uploads)
                s.ingest(fixture(mode + " 漢字", large=True), "a")
                with patch.object(
                    sync,
                    "discover",
                    lambda: crossink.discover(HOST, r.udp.getsockname()[1]),
                ):
                    sync.run_session("scan")
                sync.run_session("send")
                sync.run_session("send")
                self.assertEqual(len(r.uploads), count + 1)
                path = r.uploads[-1]
                data = r.files[path]
                self.assertEqual(s.setting("scan")["device"], r.model)
                self.assertEqual(Image.open(io.BytesIO(Book(data).cover())).size, size)
                self.assertEqual(r.client().download(path, len(data)), data)
                with self.assertRaisesRegex(ValueError, "already exists"):
                    r.client().upload(path, b"new", print)
                self.assertEqual(r.files[path], data)

    def test_switch_models_at_same_address(self):
        reader = self.reader
        original = fixture()
        book = s.ingest(original, "test")
        sync.run_session("scan", HOST)
        sync.run_session("send")
        x4 = s.copy_path(s.get(book))
        original_card = reader.files
        reader.model = "X3"
        reader.files = {}
        with self.assertRaisesRegex(ValueError, "Reader changed"):
            sync.run_session("send")
        sync.run_session("scan", HOST)
        self.assertEqual(s.health()["ready"], 0)
        self.assertEqual(len(sync.preview()["groups"]["missing"]), 1)
        sync.run_session("send")
        x3 = s.copy_path(s.get(book))
        self.assertNotEqual(x3, x4)
        self.assertNotEqual(x3.read_bytes(), x4.read_bytes())
        s.init()
        self.assertEqual(s.copy_path(s.get(book)), x3)
        self.assertEqual(s.health()["ready"], 1)
        reader.model = "X4 Pro"
        reader.files = original_card
        sync.run_session("scan", HOST)
        self.assertEqual(s.copy_path(s.get(book)), x4)
        self.assertEqual(s.health()["ready"], 1)
        self.assertEqual(s.ingest(x3.read_bytes(), "from-phone"), book)
        sync.run_session("send")
        self.assertEqual(len(reader.uploads), 2)
        self.assertEqual((s.ROOT / s.get(book)["path"]).read_bytes(), original)

    def test_x3_tall_cover(self):
        self.reader.model = "Xteink X3"
        data = io.BytesIO()
        Image.new("RGB", (600, 1800)).save(data, "PNG")
        s.ingest(Book(fixture()).rewrite(cover=data.getvalue()), "test")
        sync.run_session("scan", HOST)
        sync.run_session("send")
        epub = Book(self.reader.files[self.reader.uploads[0]])
        self.assertEqual(Image.open(io.BytesIO(epub.cover())).height, 792)

    def test_filename_and_folder_dedup(self):
        one = s.ingest(fixture("Shared Title", "Author A"), "a")
        two = s.ingest(fixture("Shared Title", "Author B"), "b")
        self.reader.files = {
            "/Author A": None,
            "/Author A/SHARED_Title.EPUB": b"unread",
        }
        sync.run_session("scan", HOST)
        groups = sync.preview()["groups"]
        self.assertEqual([x["id"] for x in groups["conflict"]], [one])
        self.assertEqual([x["id"] for x in groups["missing"]], [two])
        sync.run_session("send")
        self.assertFalse(self.reader.downloads)
        self.assertEqual(len(self.reader.uploads), 1)

    def test_cancel_scan(self):
        reader = self.reader
        sync.run_session("scan", HOST)
        before = s.setting("scan")
        reader.files = {"/new": None, "/first.epub": b"no reads"}
        reached = threading.Event()
        release = threading.Event()
        original = crossink.CrossInk.files

        def delayed(dev, path):
            if path == "/new":
                reached.set()
                release.wait(5)
            return original(dev, path)

        with TestClient(app) as api, patch.object(crossink.CrossInk, "files", delayed):
            api.post("/api/device/send", json={}).raise_for_status()
            try:
                self.assertTrue(reached.wait(3))
                state = api.get("/api/device").json()
                self.assertEqual(
                    (state["phase"], state["found"], state["done"], state["total"]),
                    ("Scanning", 1, 1, 2),
                )
                self.assertEqual(state["progress"], 0.5)
                self.assertIsNotNone(state["eta"])
                api.post("/api/device/cancel", json={}).raise_for_status()
            finally:
                release.set()
            app.state.transfer.join(3)
            self.assertEqual(api.get("/api/device").json()["phase"], "Cancelled")
            self.assertEqual(s.setting("scan"), before)
            self.assertFalse(sync.preview()["groups"]["device"])
            self.assertFalse(reader.downloads or reader.uploads)
            self.assertEqual(api.post("/api/device/cancel", json={}).status_code, 400)
        sync.run_session("scan", HOST)
        self.assertEqual(len(sync.preview()["groups"]["device"]), 1)

    def test_travel(self):
        r = self.reader
        r.files["/旅"] = None
        path = "/旅/Dune #1.epub"
        r.files[path] = fixture(
            body="The two travelers set out on foot early that morning toward the great forest beyond the hills"
        )
        sync.run_session("scan", HOST)
        sync.run_session("scan", HOST)
        self.assertEqual(len(sync.preview()["groups"]["device"]), 1)
        id = s.ingest(
            fixture(
                title="Dune #1",
                body="The two travelers set out on foot early that morning toward the great forest beyond the hills",
            ),
            "x",
        )
        self.assertEqual(
            sync.preview()["groups"]["device"][0]["suggestions"][0]["id"], id
        )
        sync.review(path, "match", id)
        sync.run_session("send")
        self.assertFalse(r.uploads)
        r.files["/second.epub"] = fixture("second")
        sync.run_session("scan", HOST)
        self.assertFalse(r.downloads)
        sync.review("/second.epub", "import")
        self.assertEqual(r.downloads, ["/second.epub"])
        self.assertEqual(s.listing()["total"], 2)
        r.files["/third.epub"] = fixture("third")
        sync.run_session("scan", HOST)
        sync.review("/third.epub", "ignore")
        sync.run_session("scan", HOST)
        self.assertFalse(sync.preview()["groups"]["device"])

    def test_interrupt(self):
        r = self.reader
        s.ingest(fixture(large=True), "a")
        sync.run_session("scan", HOST)
        r.fail_scan = True
        sync.session("send")
        self.assertFalse(r.uploads)
        r.fail_scan = False
        for failure in ("mid", "after"):
            r.drop = failure
            sync.session("send")
            self.assertEqual(sync.state["phase"], "Interrupted")
        r.drop = False
        sync.run_session("send")
        self.assertEqual(len(r.uploads), 1)
        self.assertEqual(len(sync.preview()["groups"]["unchanged"]), 1)

    def test_cancel_staged_upload(self):
        self.reader.model = "X3"
        self.check_upload_stop(0)

    def test_stop_after_verified_file(self):
        self.check_upload_stop(1)

    def check_upload_stop(self, completed):
        reader = self.reader
        for title in ("First", "Second"):
            s.ingest(fixture(title, large=True), title)
        sync.run_session("scan", HOST)
        reached = threading.Event()
        resume = threading.Event()
        original = sync.upload_progress

        def pause(started, n, total):
            original(started, n, total)
            if not reached.is_set():
                reached.set()
                resume.wait(5)

        with TestClient(app) as api, patch.object(sync, "upload_progress", pause):
            api.post("/api/device/send", json={}).raise_for_status()
            try:
                self.assertTrue(reached.wait(4))
                d = api.get("/api/device").json()
                self.assertEqual(d["phase"], "Uploading")
                self.assertEqual(d["sent"], 65536)
                self.assertGreater(d["size"], d["sent"])
                self.assertGreater(d["eta"], 0)
                api.post("/api/device/cancel-upload", json={}).raise_for_status()
                self.assertEqual(api.get("/api/device").json()["phase"], "Stopping")
            finally:
                resume.set()
            app.state.transfer.join(4)
            d = api.get("/api/device").json()
            self.assertEqual((d["phase"], d["done"]), ("Cancelled", completed))
            self.assertEqual(
                api.post("/api/device/cancel-upload", json={}).status_code, 400
            )
        self.assertEqual(len(reader.uploads), completed)
        self.assertEqual(
            len([p for p in reader.files if p.endswith(".epub")]), completed
        )
        with s.db() as db:
            self.assertFalse(
                db.execute("select * from jobs where kind!='convert'").fetchall()
            )
            self.assertFalse(db.execute("select * from outgoing").fetchall())
        sync.run_session("resume")
        self.assertEqual(len(reader.uploads), completed)
        sync.run_session("send")
        self.assertEqual(len(set(reader.uploads)), 2)
        self.assertEqual(len(reader.uploads), 2)
        for path in reader.uploads:
            self.assertIsNone(Book(reader.files[path]).zip.testzip())

    def test_resume(self):
        for name in ["first", "second"]:
            s.ingest(fixture(name), "a")
        sync.run_session("scan", HOST)
        stop = threading.Event()
        stop.set()
        sync.run_session("send", stop=stop)
        self.assertFalse(self.reader.uploads)
        with TestClient(app):
            for _ in range(60):
                if len(self.reader.uploads) == 2:
                    break
                time.sleep(0.1)
            self.assertEqual(len(self.reader.uploads), 2)

    def test_update_and_size(self):
        r = self.reader
        id = s.ingest(fixture(), "test")
        sync.run_session("scan", HOST)
        sync.run_session("send")
        old = s.get(id)
        original = (s.ROOT / old["path"]).read_bytes()
        s.ingest(Book(original).rewrite({"publisher": "New publisher"}), "test", old)
        self.assertEqual(len(sync.preview()["groups"]["outdated"]), 1)
        sync.run_session("send")
        self.assertEqual(len(r.uploads), 1)
        sync.run_session("update", update=id)
        self.assertEqual(len(r.uploads), 2)
        self.assertFalse(sync.preview()["groups"]["outdated"])
        r.bad_size = True
        with self.assertRaisesRegex(ValueError, "size mismatch"):
            r.client().upload("/Books/test.epub", b"abc", lambda *_: None)

    def test_travel_exact(self):
        data = fixture()
        self.reader.files["/phone.epub"] = data
        self.reader.hashes["/phone.epub"] = sync.digest(data)
        sync.run_session("scan", HOST)
        id = s.ingest(data, "home")
        sync.run_session("send")
        groups = sync.preview()["groups"]
        self.assertEqual(len(groups["device"]), 1)
        self.assertFalse(self.reader.downloads)
        self.assertTrue(groups["device"][0]["exact"])
        self.assertFalse(groups["missing"])
        sync.review("/phone.epub", "match", id)
        sync.run_session("send")
        self.assertFalse(sync.preview()["groups"]["device"])
        self.assertFalse(self.reader.uploads)
