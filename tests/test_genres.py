import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from booksync import genre_queue as queue, metadata, store as s
from booksync.epub import Book
from booksync.genres import classify
from tests.test_booksync import fixture


class GenreTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.enterContext(patch.object(s, "ROOT", Path(root.name)))
        s.init()

    def test_normalize_and_preserve_sources(self):
        raw = (
            "Dogs--Fiction; Detective and mystery stories; Dartmoor (England)--Fiction"
        )
        self.assertEqual(classify(raw), "Mystery")
        self.assertEqual(
            classify("Sci-Fi; FICTION / Science Fiction; Science fiction"),
            "Science Fiction",
        )
        self.assertEqual(classify("England; 1920-1940"), "")
        book = s.ingest(Book(fixture()).rewrite({"genres": raw}), "a")
        current = s.detail(book)
        self.assertEqual(current["genres"], "Mystery")
        self.assertIn(
            raw, [x["value"] for x in current["history"] if x["field"] == "subjects"]
        )
        queue.start()
        self.assertEqual(queue.status()["total"], 0)

    def test_work_fallback_and_review(self):
        data = Book(fixture()).rewrite({"isbn": "9780441172719"})
        id = s.ingest(data, "a")
        s.set_read([id], True)
        queue.start()
        with patch.object(metadata, "cached", side_effect=[None]) as cache:
            queue.tick()
            self.assertEqual(queue.status()["pending"], 1)
        s.init()
        edition = json.dumps(
            {"subjects": ["Fiction"], "works": [{"key": "/works/OL12W"}]}
        )
        work = json.dumps(
            {"subjects": ["Time travel--Fiction", "Science fiction", "England"]}
        )
        with patch.object(metadata, "cached", side_effect=[edition, work]) as cache:
            queue.tick()
            self.assertEqual(
                cache.call_args.args[0], "https://openlibrary.org/works/OL12W.json"
            )
        job = queue.status(0)
        self.assertEqual(job["ready"], 1)
        self.assertEqual(job["items"][0]["suggestion"], "Science Fiction")
        self.assertEqual(s.get(id)["genres"], "")
        self.assertEqual((s.ROOT / s.get(id)["path"]).read_bytes(), data)
        queue.review(job["run"], id, "Science Fiction")
        result = s.detail(id)
        self.assertTrue(result["has_read"])
        self.assertEqual(result["genres"], "Science Fiction")
        self.assertEqual(
            Book((s.ROOT / result["path"]).read_bytes()).fields["genres"],
            "Science Fiction",
        )
        self.assertTrue(
            any(
                x["field"] == "subjects" and "England" in x["value"]
                for x in result["history"]
            )
        )
        self.assertTrue(
            any(
                x["field"] == "genres" and x["url"].endswith("/works/OL12W.json")
                for x in result["history"]
            )
        )
        self.assertEqual(s.health()["missing_genres"], 0)
        self.assertEqual(queue.status()["resolved"], 1)

    def test_title_lookup_and_cancel(self):
        first = s.ingest(fixture("A title"), "a")
        s.ingest(fixture("Other"), "b")
        queue.start()
        hit = {"title": "A title", "author": "Zoë", "id": "OL1W"}
        with (
            patch.object(
                metadata, "search", return_value={"works": [hit], "more": False}
            ),
            patch.object(
                metadata, "cached", return_value=b'{"subjects":["Love stories"]}'
            ),
        ):
            queue.tick()
        job = queue.status(0)
        self.assertEqual(job["items"][0]["suggestion"], "Romance")
        queue.stop(job["run"])
        queue.tick()
        self.assertEqual(queue.status()["cancelled"], 1)
        with self.assertRaises(ValueError):
            queue.start()
        queue.review(job["run"], first, None)
        self.assertEqual(s.get(first)["genres"], "")
        queue.start()
        queue.stop(job["run"])
        self.assertEqual(queue.status()["pending"], 2)
        with patch.object(
            metadata, "search", return_value={"works": [hit, hit], "more": False}
        ):
            queue.tick()
        self.assertEqual(queue.status()["skipped"], 1)

    def test_failed_and_stale(self):
        id = s.ingest(fixture("A"), "a")
        s.ingest(fixture("B"), "b")
        queue.start()
        with patch.object(
            queue,
            "lookup",
            side_effect=[
                (
                    "Nature",
                    "Natural history",
                    "https://openlibrary.org/works/OL2W.json",
                ),
                ValueError("Unavailable"),
            ],
        ):
            queue.tick()
            queue.tick()
        job = queue.status()
        self.assertEqual(job["failed"], 1)
        s.ingest(fixture("New title"), "a", s.get(id))
        with self.assertRaisesRegex(ValueError, "changed"):
            queue.review(job["run"], id, "Nature")
        self.assertEqual(s.get(id)["genres"], "")
