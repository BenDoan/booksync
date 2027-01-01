"""Reader and metadata end-to-end checks. Build the UI and install Playwright + Chromium first."""

import os
import shutil
import socket
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import uvicorn
from playwright.sync_api import expect, sync_playwright

from booksync import crossink, genre_queue, metadata, store, sync
from booksync.app import app
from booksync.epub import Book
from tests.mock_reader import HOST, MockReader
from tests.test_booksync import fixture


def lookup(code):
    if code == "OL12M":
        return {
            "fields": {"title": "Edition title", "isbn": "9780141439471"},
            "url": "https://openlibrary.org/books/OL12M.json",
            "cover": "",
        }
    if code == "1234":
        raise ValueError("Invalid ISBN")
    failed = code == "9780141439518"
    return {
        "fields": {"title": "Updated " + code, "publisher": "New press", "isbn": code},
        "cover_status": "failed" if failed else "missing",
        "cover_error": "HTTP 429 Too Many Requests. Tried 4 times. Retry in 60 seconds."
        if failed
        else None,
        "url": "https://example.org/" + code,
        "cover": "",
    }


def exercise(url, reader):
    ids = {}
    for title, code in [
        ("First", "9780141439518"),
        ("Second", "9780141439846"),
        ("Third", ""),
        ("Fourth", ""),
    ]:
        data = Book(
            fixture(title, body="word " * 500 if title == "Third" else "Hello reader")
        ).rewrite({"isbn": code, "publisher": "Original press"})
        ids[title] = store.ingest(data, title)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=None
            if os.getenv("GITHUB_ACTIONS")
            else shutil.which("chromium")
        )
        page = browser.new_page()
        page.set_default_timeout(5000)

        def disconnected(route):
            route.abort("connectionfailed")

        page.route("**/api/**", disconnected)
        page.goto(url + "?tab=unknown")
        notice = page.locator(".connection-notice")
        expect(notice).to_contain_text("Can’t reach the BookSync server")
        expect(page.get_by_text("Failed to fetch", exact=False)).to_have_count(0)
        page.unroute("**/api/**", disconnected)
        expect(notice).to_have_count(0)
        expect(page.locator(".volume")).to_have_count(4)
        expect(page.get_by_role("heading", name="Library", exact=True)).to_be_visible()
        sort = page.get_by_label("Sort", exact=True)
        sort.select_option("pages_desc")
        expect(page.locator(".volume").first).to_contain_text(
            "≈ 3 pages", timeout=12000
        )
        expect(page.locator(".volume").first).to_contain_text("Third")
        sort.select_option("pages")
        expect(page.locator(".volume").last).to_contain_text("Third")
        expect(page.locator(".volume").first).to_contain_text("≈ 1 page")
        sort.select_option("recent")
        starred = page.get_by_role("button", name="Starred", exact=True)
        page.get_by_role("button", name="Star Second", exact=True).click()
        expect(
            page.get_by_role("button", name="Unstar Second", exact=True)
        ).to_be_enabled()
        starred.click()
        expect(page.locator(".volume")).to_have_count(1)
        page.reload()
        expect(starred).to_have_attribute("aria-pressed", "true")
        page.get_by_role("button", name="Utils").click()
        expect(page).to_have_url(url + "/?tab=utils")
        page.reload()
        report = page.get_by_role("region", name="Book titles")
        expect(report.locator("li")).to_have_text(sorted(ids))
        with page.expect_download() as download:
            report.get_by_role("button", name="Download .txt").click()
        assert download.value.path().read_text().splitlines() == sorted(ids)
        page.evaluate("window.print = () => { window.printRequested = true }")
        report.get_by_role("button", name="Print titles").click()
        assert page.evaluate("window.printRequested")
        page.emulate_media(media="print")
        expect(page.locator("body")).to_have_text(
            " ".join(sorted(ids)), use_inner_text=True
        )
        page.emulate_media(media="screen")
        page.go_back()
        expect(starred).to_have_attribute("aria-pressed", "true")
        expect(page.locator(".volume")).to_have_count(1)
        page.get_by_role("button", name="Bulk update", exact=True).click()
        expect(page.locator(".batch-book")).to_have_count(1)
        page.get_by_text("Select all", exact=True).click()
        page.get_by_role("button", name="Unstar selected", exact=True).click()
        expect(page.get_by_text("No books match this filter.")).to_be_visible()
        starred.click()
        page.locator(".volume").filter(has_text="Second").click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_role("button", name="Star Second", exact=True).click()
        expect(
            dialog.get_by_role("button", name="Unstar Second", exact=True)
        ).to_be_enabled()
        page.get_by_label("genres", exact=True).fill("Adventure; Travel")
        page.get_by_role("button", name="Mark as read").click()
        expect(page.get_by_role("button", name="Mark as unread")).to_be_visible()
        page.get_by_text("Save changes", exact=True).click()
        expect(page.get_by_role("dialog")).to_have_count(0)
        genre = page.get_by_label("Genre", exact=True)
        status = page.get_by_label("Read status")
        genre.select_option("Travel")
        status.select_option("read")
        page.reload()
        expect(genre).to_have_value("Travel")
        expect(page.locator(".volume")).to_have_count(1)
        expect(page.locator(".volume")).to_contain_text("Second")
        expect(page.locator(".volume")).not_to_contain_text("Travel")
        expect(page.locator(".read-mark")).to_be_visible()
        page.get_by_role("button", name="Bulk update", exact=True).click()
        expect(page.locator(".batch-book")).to_have_count(1)
        page.get_by_text("Select all", exact=True).click()
        page.get_by_role("button", name="Mark as unread").click()
        expect(page.get_by_role("dialog")).to_have_count(0)
        expect(page.get_by_text("No books match this filter.")).to_be_visible()
        status.select_option("unread")
        expect(page.locator(".volume")).to_have_count(1)
        expect(page.locator(".read-mark")).to_have_count(0)
        page.get_by_text("Library health", exact=True).click()
        expect(page).to_have_url(url + "/?tab=health")
        page.reload()
        expect(page.get_by_text("Missing genres", exact=True)).to_be_visible()
        with patch.object(genre_queue, "lookup", return_value=None) as lookup_genres:
            page.get_by_text("Fetch missing genres", exact=True).click()
            expect(page.get_by_label("Genre lookup progress")).to_be_visible()
            page.get_by_text("Cancel lookup", exact=True).click()
            expect(page.get_by_text("Lookup stopped", exact=False)).to_be_visible()
            lookup_genres.return_value = (
                "Mystery",
                "Detective fiction",
                "https://openlibrary.org/works/OL12W.json",
            )
            with page.expect_response(
                lambda r: (
                    r.url.endswith("/api/genre-fetch") and r.request.method == "POST"
                )
            ):
                page.get_by_text("Fetch missing genres", exact=True).click()
            page.reload()
            page.get_by_text("Review results", exact=True).click(timeout=12000)
            expect(page.get_by_label("Genres for Second")).to_have_count(0)
            expect(page.get_by_label("Genres for Third")).to_have_value("Mystery")
            assert not store.get(ids["Third"])["genres"]
            page.get_by_label("Genres for Third").fill("Mystery; Crime")
            page.get_by_text("Save genres (3)", exact=True).click()
            expect(page.get_by_role("dialog")).to_have_count(0)
            assert store.get(ids["Third"])["genres"] == "Mystery; Crime"
            assert store.get(ids["Second"])["genres"] == "Adventure; Travel"
        storage = page.get_by_role("region", name="Size on disk")
        expect(storage.get_by_text("Library EPUBs", exact=False)).to_be_visible()
        expect(storage).to_contain_text("Reader copies")
        ranked = page.get_by_role("region", name="Largest books").get_by_role("button")
        expect(ranked).to_have_count(4)
        size = ranked.first.locator("strong").inner_text()
        ranked.first.click()
        expect(page.get_by_title("EPUB file size")).to_contain_text(size)
        page.get_by_label("Close", exact=True).click()
        page.get_by_text("Missing or invalid ISBNs").click()
        expect(page).to_have_url(url + "/?tab=library&scope=isbn")
        page.reload()
        expect(
            page.get_by_role("heading", name="Missing or invalid ISBNs")
        ).to_be_visible()
        page.go_back()
        expect(page.get_by_role("heading", name="Library health")).to_be_visible()
        page.go_forward()
        page.get_by_label("Remove filter").click()
        expect(page).to_have_url(url + "/?tab=library")
        # Slow the upload to exercise cancellation before FastAPI receives a complete EPUB.
        session = page.context.new_cdp_session(page)
        session.send("Network.enable")

        def throttle(rate):
            session.send(
                "Network.emulateNetworkConditions",
                dict(
                    offline=False,
                    latency=0,
                    uploadThroughput=rate,
                    downloadThroughput=-1,
                ),
            )

        throttle(20000)
        chooser = page.locator("input[type=file]")
        try:
            chooser.set_input_files(
                [
                    {
                        "name": "cancel.epub",
                        "mimeType": "application/epub+zip",
                        # Keep the body larger than Chromium's upload buffers.
                        "buffer": fixture("Cancelled", body="x" * (4 * 1024 * 1024)),
                    },
                    {
                        "name": "queued.epub",
                        "mimeType": "application/epub+zip",
                        "buffer": fixture("Queued"),
                    },
                ]
            )
            expect(page.locator(".upload-panel")).to_contain_text("remaining")
            expect(page.locator(".upload-panel")).to_contain_text("MB")
            with page.expect_event(
                "requestfailed",
                predicate=lambda req: (
                    req.method == "POST" and req.url == url + "/api/books"
                ),
            ) as aborted:
                page.get_by_text("Cancel upload", exact=True).click()
            assert aborted.value.failure == "net::ERR_ABORTED"
            expect(page.get_by_text("Upload stopped", exact=False)).to_be_visible()
        finally:
            throttle(-1)
            session.detach()
        assert store.listing()["total"] == 4
        first = store.get(ids["First"])
        chooser.set_input_files(
            {
                "name": "retry.epub",
                "mimeType": "application/epub+zip",
                "buffer": (store.ROOT / first["path"]).read_bytes(),
            }
        )
        expect(
            page.get_by_text("0 added · 1 duplicate skipped", exact=True)
        ).to_be_visible()
        assert store.listing()["total"] == 4
        search = page.get_by_label("Search title, author, or ISBN")
        search.click()
        expect(search).to_have_css("border-radius", "0px")
        assert (
            search.evaluate("el=>getComputedStyle(el,'::placeholder').opacity") == "0"
        )
        search.fill("First")
        page.locator(".volume").filter(has_text="First").first.click()
        expect(page.get_by_text("≈ 1 page")).to_be_visible()
        with (
            patch.object(
                metadata,
                "search",
                return_value={
                    "works": [{"id": "OL1W", "title": "First", "author": "Zoë"}],
                    "more": False,
                },
            ) as find,
            patch.object(
                metadata,
                "editions",
                return_value={
                    "editions": [
                        {
                            "id": "OL12M",
                            "isbn": "9780141439471",
                            "title": "First",
                            "has_cover": True,
                        }
                    ],
                    "more": False,
                },
            ),
        ):
            page.get_by_text("Find ISBN", exact=True).click()
            expect(
                page.get_by_text("English editions only · Covers first")
            ).to_be_visible()
            expect(page.get_by_text("Cover listed", exact=False)).to_be_visible()
            page.get_by_text("Use ISBN only").click()
            expect(page.get_by_label("ISBN for First", exact=True)).to_have_value(
                "9780141439471"
            )
            expect(page.get_by_label("Title for First", exact=True)).to_have_value(
                "First"
            )
            find.assert_called_once_with("First", "Zoë", 1)
            assert store.get(ids["First"])["isbn"] == "9780141439518"
        page.get_by_label("Close", exact=True).click()
        page.locator(".volume").filter(has_text="First").first.click()
        page.get_by_text("Look up", exact=True).click()
        missing_cover = page.get_by_text(
            "No cover found on Open Library for this edition."
        )
        failed_cover = page.get_by_text("HTTP 429 Too Many Requests")
        expect(failed_cover).to_contain_text("Your current cover will be kept.")
        expect(failed_cover).to_contain_text("Retry in 60 seconds.")
        expect(page.get_by_label("Title for First", exact=True)).to_have_value(
            "Updated 9780141439518"
        )
        expect(
            page.locator(".comparison").first.get_by_role("checkbox")
        ).to_be_checked()
        page.get_by_label("Close", exact=True).click()
        search.fill("")
        lower = store.ingest(fixture("A walk in the park"), "walk.epub")
        page.get_by_text("Library health", exact=True).click()
        page.get_by_text("Title capitalization", exact=True).click()
        expect(page).to_have_url(url + "/?tab=library&scope=capitalization")
        page.locator(".volume").filter(has_text="A walk in the park").click()
        page.get_by_text("Use title case", exact=True).click()
        expect(page.get_by_label("title EPUB", exact=True)).to_have_value(
            "A Walk in the Park"
        )
        page.get_by_label("Close", exact=True).click()
        assert store.get(lower)["title"] == "A walk in the park"
        page.get_by_role("button", name="Bulk update", exact=True).click()
        page.get_by_text("Select all", exact=True).click()
        page.get_by_text("Review title case", exact=True).click()
        expect(
            page.get_by_label("Title for A walk in the park", exact=True)
        ).to_have_value("A Walk in the Park")
        page.get_by_text("Update 1 book", exact=True).click()
        expect(page.get_by_role("dialog").get_by_role("status")).to_contain_text(
            "1 saved"
        )
        page.get_by_label("Close", exact=True).click()
        expect(page.locator(".volume")).to_have_count(0)
        assert store.get(lower)["title"] == "A Walk in the Park"
        store.delete_book(lower, store.get(lower)["hash"])
        extra = store.ingest(fixture("First", body="Alternate text"), "alternate")
        page.get_by_text("Library health", exact=True).click()
        page.get_by_text("Possible duplicates", exact=True).click()
        group = page.locator(".duplicate-group")
        expect(group.get_by_text("Same title and author", exact=True)).to_be_visible()
        expect(group.locator(".volume")).to_have_count(2)
        expect(group.get_by_text("First.epub", exact=True)).to_be_visible()
        expect(
            group.get_by_text("First-" + extra[:8] + ".epub", exact=True)
        ).to_be_visible()
        group.locator(".volume").first.hover()
        expect(group.locator(".delete-book")).to_have_count(0)
        page.get_by_label("List view").click()
        group.locator(".volume").filter(has_text=extra[:8]).click()
        expect(page.get_by_label("title EPUB", exact=True)).to_have_value("First")
        page.get_by_label("Close", exact=True).click()
        # Confirm the exact file when two books have the same title.
        group_item = group.locator(".library-book").filter(has_text=extra[:8])
        group_item.get_by_role("button", name="Delete First by").click()
        expect(page.get_by_role("dialog")).to_contain_text(extra[:8])
        page.get_by_text("Delete permanently").click()
        expect(page.get_by_role("dialog")).to_have_count(0)
        page.get_by_label("Grid view").click()
        page.get_by_label("Remove filter").click()
        store.ingest(fixture("Disposable"), "test")
        search.fill("Disposable")
        cover = page.locator(".volume").filter(has_text="Disposable").first
        cover.hover()
        expect(page.locator(".grid .delete-book")).to_have_count(0)
        cover.click()
        page.get_by_text("Delete book", exact=True).click()
        page.get_by_text("Cancel", exact=True).click()
        page.get_by_text("Delete book", exact=True).click()
        page.get_by_text("Delete permanently").click()
        expect(page.locator(".volume")).to_have_count(0)
        assert store.listing("Disposable")["total"] == 0
        search.fill("")
        page.get_by_text("Reader sync", exact=True).click()
        expect(page.get_by_role("heading", name="Reader", exact=True)).to_be_visible()
        expect(page.get_by_text("Xteink", exact=False)).to_have_count(0)
        page.get_by_label("Reader IP address").fill(HOST)
        release = threading.Event()
        original = crossink.CrossInk.files

        def slow_folder(dev, path):
            if path == "/Inbox":
                release.wait(10)
            return original(dev, path)

        reader.files["/Inbox"] = None
        first = store.get(ids["First"])
        reader.files["/Inbox/Example.epub"] = (store.ROOT / first["path"]).read_bytes()
        with patch.object(crossink.CrossInk, "files", slow_folder):
            try:
                page.get_by_text("Connect & scan").click()
                expect(page.get_by_label("Scan progress")).to_have_attribute(
                    "value", "0.5"
                )
                page.get_by_text("Cancel scan", exact=True).click()
                expect(page.get_by_text("Cancelling…", exact=False)).to_be_visible()
            finally:
                release.set()
            expect(page.get_by_text("Scan cancelled.", exact=False)).to_be_visible()
        page.get_by_text("Connect & scan").click()
        expect(page.get_by_role("heading", name="Xteink X3")).to_be_visible()
        expect(page.get_by_text("Missing · 4")).to_be_visible()

        def picco(route):
            route.fulfill(
                json={
                    "phase": "Ready",
                    "busy": False,
                    "live": {
                        "device": "picco",
                        "version": "2.1.0-picco",
                        "host": HOST,
                    },
                }
            )

        page.route("**/api/device", picco)
        page.reload()
        expect(page.get_by_role("heading", name="Boox Picco")).to_be_visible()
        expect(page.get_by_text("Xteink", exact=False)).to_have_count(0)
        page.unroute("**/api/device", picco)

        # A cached inventory remains useful even with the reader offline.
        def offline(route):
            route.fulfill(
                json={
                    "phase": "Offline",
                    "live": None,
                    "busy": False,
                    "scan": store.setting("scan"),
                }
            )

        page.route("**/api/device", offline)
        page.reload()
        expect(page.get_by_text("Cached scan", exact=False)).to_be_visible()
        expect(page.get_by_role("heading", name="Reader", exact=True)).to_be_visible()
        expect(page.get_by_text("Xteink", exact=False)).to_have_count(0)
        expect(page.get_by_text("CrossInk", exact=False)).to_have_count(0)
        page.get_by_text("Library health", exact=True).click()
        expect(
            page.get_by_text("prepared for your reader", exact=False)
        ).to_be_visible()
        page.unroute("**/api/device", offline)
        page.go_back()
        expect(page.get_by_role("heading", name="Xteink X3")).to_be_visible()
        reader.pause = threading.Event()
        try:
            page.get_by_role("button", name="Sync missing books").click()
            expect(page.get_by_text("Verifying file…", exact=False)).to_be_visible()
            expect(page.get_by_label("Upload progress")).to_be_visible()
            page.get_by_text("Stop after this file").click()
            expect(
                page.get_by_text("Finishing current file…", exact=False)
            ).to_be_visible()
        finally:
            reader.pause.set()
        expect(page.get_by_text("Upload stopped", exact=False)).to_be_visible()
        assert len(reader.uploads) == 1
        page.get_by_role("button", name="Sync missing books").click()
        expect(page.get_by_text("Up to date · 4")).to_be_visible(timeout=15000)
        assert len(reader.uploads) == 4
        assert not reader.downloads
        expect(page.get_by_role("button", name="Sync missing books")).to_be_disabled()
        page.get_by_text("Device only · 1").click()
        expect(page).to_have_url(url + "/?tab=sync&group=device")
        page.reload()
        expect(page.get_by_text("Device only · 1")).to_have_attribute(
            "aria-pressed", "true"
        )
        page.go_back()
        expect(page.get_by_text("Missing · 0")).to_have_attribute(
            "aria-pressed", "true"
        )
        page.go_forward()
        page.get_by_text("Review", exact=True).click()
        dialog = page.get_by_role("dialog")
        with patch.object(
            crossink.CrossInk, "download", side_effect=ValueError("Reader unavailable")
        ):
            dialog.get_by_text("Import to library").click()
            expect(dialog.get_by_role("alert")).to_contain_text("Reader unavailable")
        original_download = crossink.CrossInk.download
        release.clear()

        def slow_download(dev, path, size):
            release.wait(10)
            return original_download(dev, path, size)

        with patch.object(crossink.CrossInk, "download", slow_download):
            try:
                dialog.get_by_text("Import to library").click()
                expect(dialog.get_by_role("status")).to_contain_text(
                    "Importing… Example.epub"
                )
                expect(dialog.get_by_role("button", name="Importing…")).to_be_disabled()
                expect(dialog.get_by_text("Ignore")).to_be_disabled()
                expect(dialog.get_by_label("Close", exact=True)).to_be_disabled()
            finally:
                release.set()
            expect(dialog).to_have_count(0)
            expect(page.get_by_text("Book imported into library")).to_be_visible()
            expect(page.get_by_text("Device only · 0")).to_be_visible()
            assert reader.downloads == ["/Inbox/Example.epub"]
        # The imported EPUB duplicates a synced book. Remove only the extra file.
        page.get_by_text("Conflicts · 1").click()
        duplicate = sync.preview()["groups"]["conflict"][0]["path"]
        remove = page.get_by_role("button", name=f"Delete {duplicate} from reader")
        remove.click()
        expect(dialog).to_contain_text(duplicate)
        dialog.get_by_text("Cancel", exact=True).click()
        assert not reader.deletions
        remove.click()
        dialog.get_by_role("button", name="Delete from reader").click()
        expect(page.get_by_text("Book deleted from reader")).to_be_visible()
        expect(remove).to_have_count(0)
        expect(page.get_by_text("Conflicts · 0")).to_be_visible()
        expect(page.get_by_text("Up to date · 4")).to_be_visible()
        assert reader.deletions == [duplicate]
        assert reader.downloads == ["/Inbox/Example.epub"]
        page.get_by_text("Library health", exact=True).click()
        page.get_by_role("button", name="Bulk update", exact=True).click()
        page.get_by_text("Select ISBNs on page").click()
        page.get_by_label("ISBN for Third").fill("9780141321004")
        page.get_by_label("ISBN for Fourth").fill("1234")
        page.get_by_text("Look up selected").click()
        expect(page.get_by_text("Update 3 books")).to_be_enabled()
        expect(missing_cover).to_have_count(2)
        expect(failed_cover).to_be_visible()
        assert store.get(ids["First"])["title"] == "First"
        page.get_by_text("Clear all").click()
        expect(page.get_by_text("Update 0 books")).to_be_disabled()
        page.get_by_text("Select all").click()
        page.locator(".bulk-tools").get_by_text("Publisher").click()
        page.get_by_label("Include Second").uncheck()
        page.set_viewport_size({"width": 390, "height": 844})
        page.get_by_text("Update 2 books").click()
        expect(page.get_by_role("dialog").get_by_role("status")).to_have_text(
            "2 saved · 1 failed · 1 skipped"
        )
        assert store.get(ids["First"])["cover"] == first["cover"]
        page.get_by_text("Review failed books").click()
        expect(page.get_by_label("ISBN for Fourth")).to_have_value("1234")
        expect(page.locator(".batch-book input:checked")).to_have_count(1)
        page.get_by_label("Close", exact=True).click()
        with store.db() as db:
            db.executemany(
                "insert into books(id,title,author,invalid,isbn,isbn_ok,added) values(?,?,?,'','9780141439518',1,0)",
                [(str(i), f"Extra {i}", "Sample") for i in range(51)],
            )
            db.execute(
                "insert into search select id,title,author,isbn,publisher from books where added=0"
            )
        page.get_by_role("button", name="Bulk update", exact=True).click()
        page.get_by_label("ISBN for Fourth").fill("9780141439471")
        page.get_by_label("Find books").fill("Extra")
        expect(page.locator(".batch-book")).to_have_count(48)
        page.get_by_text("Select all", exact=True).click()
        expect(page.get_by_text("52 selected")).to_be_visible()
        page.get_by_text("Next", exact=True).click()
        expect(page.locator(".batch-book input:checked")).to_have_count(3)
        page.get_by_label("Find books").fill("")
        expect(page.get_by_label("ISBN for Fourth")).to_have_value("9780141439471")
        page.get_by_text("Clear", exact=True).click()
        page.get_by_text("Select all", exact=True).click()
        expect(page.get_by_text("55 selected")).to_be_visible()
        expect(page.get_by_text("Look up selected")).to_be_enabled()
        page.get_by_text("Clear", exact=True).click()
        page.get_by_label("Close", exact=True).click()
        fifth = store.ingest(Book(fixture("Fifth")).rewrite({"isbn": ""}), "Fifth")
        page.get_by_role("button", name="Bulk update", exact=True).click()
        page.get_by_label("Find books").fill("Fifth")
        page.get_by_text("Fifth", exact=True).click()
        with (
            patch.object(
                metadata,
                "search",
                return_value={
                    "works": [{"id": "OL1W", "title": "Fifth", "author": "Writer"}],
                    "more": False,
                },
            ),
            patch.object(
                metadata,
                "editions",
                return_value={
                    "editions": [
                        {"id": "OL11M", "title": "First edition"},
                        {
                            "id": "OL12M",
                            "title": "Second edition",
                            "isbn": "9780141439471",
                        },
                    ],
                    "more": False,
                },
            ),
        ):
            page.get_by_text("Look up selected").click()
            page.get_by_text("Choose edition", exact=True).click()
            expect(page.get_by_text("Update 0 books")).to_be_disabled()
            page.get_by_text("Use all metadata").nth(1).click()
            title = page.get_by_label("Title for Fifth", exact=True)
            expect(title).to_have_value("Edition title")
            title.fill("My title")
            assert not store.get(fifth)["isbn"]
            page.get_by_text("Update 1 book", exact=True).click()
            expect(page.get_by_role("dialog").get_by_role("status")).to_contain_text(
                "1 saved"
            )
        detail = store.detail(fifth)
        assert detail["title"] == "My title" and detail["isbn"] == "9780141439471"
        assert any(
            h["field"] == "isbn" and "OL12M" in h["url"] for h in detail["history"]
        )
        assert any(
            h["field"] == "title" and h["source"] == "Manual" for h in detail["history"]
        )
        page.get_by_label("Close", exact=True).click()
        page.get_by_role("button", name="Bulk update", exact=True).click()
        page.get_by_label("Find books").fill("My title")
        page.get_by_role("dialog").get_by_text("My title", exact=True).click()
        page.get_by_text("Edit selected").click()
        page.get_by_label("Publisher for My title", exact=True).fill("My press")
        page.get_by_text("Update 1 book", exact=True).click()
        expect(page.get_by_role("dialog").get_by_role("status")).to_contain_text(
            "1 saved"
        )
        assert store.detail(fifth)["publisher"] == "My press"
        browser.close()
    for name, id in ids.items():
        record = store.detail(id)
        book = Book((store.ROOT / record["path"]).read_bytes())
        assert book.fields["publisher"] == "Original press"
        if name in ("First", "Third"):
            assert book.fields["title"] == "Updated " + record["isbn"]
            assert any(
                h["field"] == "title" and h["source"] == "Open Library"
                for h in record["history"]
            )
        else:
            assert book.fields["title"] == name
    assert store.health()["isbn"] == 1


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as root,
        patch.object(store, "ROOT", Path(root)),
        patch.object(metadata, "lookup", lookup),
        closing(MockReader(model="X3")) as reader,
        patch.object(sync, "CrossInk", reader.client),
        socket.socket() as sock,
    ):
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            exercise(f"http://127.0.0.1:{sock.getsockname()[1]}", reader)
            print("X3 sync and bulk update browser checks passed")
        finally:
            server.should_exit = True
            thread.join(5)
