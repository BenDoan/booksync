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
from PIL import Image

from booksync import crossink, metadata, sync
from booksync import store as s
from booksync.app import app
from booksync.epub import Book, isbn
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
            cache.return_value = json.dumps(
                {
                    "numFound": 11,
                    "docs": [
                        {
                            "key": "/works/OL1W",
                            "title": "A & B",
                            "author_name": ["J. Doe"],
                            "edition_count": 2,
                        }
                    ],
                }
            )
            result = metadata.search("A & B", "Unknown")
            self.assertNotIn("author=", cache.call_args.args[0])
            self.assertTrue(result["more"])
            self.assertEqual(result["works"][0]["id"], "OL1W")
            entries = [
                {"key": "/books/OL2M", "title": "Older edition"},
                {
                    "key": "/books/OL3M",
                    "isbn_10": ["0-306-40615-2"],
                    "languages": [{"key": "/languages/eng"}],
                },
            ]
            cache.return_value = json.dumps({"entries": entries, "size": 22})
            result = metadata.editions("OL1W", 2)
            self.assertTrue(
                cache.call_args.args[0].endswith(
                    "/works/OL1W/editions.json?limit=20&offset=20"
                )
            )
            self.assertFalse(result["more"])
            self.assertEqual(
                [e["isbn"] for e in result["editions"]], ["", "9780306406157"]
            )
            self.assertEqual(result["editions"][1]["language"], "eng")
            cache.return_value = json.dumps(entries[0])
            match = metadata.lookup("OL2M")
            self.assertEqual(match["fields"], {"title": "Older edition"})
            self.assertTrue(match["url"].endswith("/books/OL2M.json"))
            with self.assertRaises(ValueError):
                metadata.editions("OL2M")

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
                json={"title": "Dune", "authors": [{"key": "/authors/OL123A"}]},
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


class ReaderTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.enterContext(patch.object(s, "ROOT", Path(root.name)))
        s.init()
        self.reader = MockReader()
        self.addCleanup(self.reader.close)
        self.enterContext(patch.object(sync, "CrossInk", self.reader.client))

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
                title="Other title",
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
        sync.review("/second.epub", "import")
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
        sync.run_session("scan", HOST)
        id = s.ingest(data, "home")
        sync.run_session("send")
        groups = sync.preview()["groups"]
        self.assertEqual(len(groups["device"]), 1)
        self.assertTrue(groups["device"][0]["exact"])
        self.assertFalse(groups["missing"])
        sync.review("/phone.epub", "match", id)
        sync.run_session("send")
        self.assertFalse(sync.preview()["groups"]["device"])
        self.assertFalse(self.reader.uploads)
