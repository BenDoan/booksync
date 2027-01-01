# BookSync

BookSync is a personal web library for DRM-free EPUBs. One FastAPI process serves the React app, indexes books with SQLite FTS5, prepares X3 and X4 Pro copies and talks directly to [CrossInk](docs/crossink.md). See the [implementation plan](PLAN.md).

## Run locally

Use Python 3.11+ with venv and SQLite FTS5, Bash, and Node.js 22.12+ with npm. On Debian, install `python3-venv` and check the Node version available in your release. From this directory run:

```sh
./run
```

The script creates a virtual environment, installs locked dependencies, builds the frontend and starts the app on all IPv4 interfaces (`0.0.0.0:8090`). The first build requires internet access. Subsequent launches check input hashes. Run one instance per data directory so there is a single owner of device and lookup queues.

Use **Add books** or drop one or more EPUBs onto the page. Open a cover to read chapters, download the managed EPUB or edit its metadata. The browser reader displays text and local raster images with simplified formatting. Scripts, external content and publisher styles are excluded. BookSync does not track your page position. Page counts use EPUB page lists or page break markers. The ≈ symbol marks estimates based on 250 words per page. Choose **Fewest pages** or **Most pages** to sort the library by length. BookSync counts uncached books in the background and refreshes the order as results arrive. Books without a count sort last. Opening a book also caches its page count. Use the trash icon on a list row, including in duplicate groups, or choose **Delete book** in book details. Check the file path before confirming. Deletion requires confirmation and permanently removes the library EPUB and its history. Copies on readers remain available.

## Print book titles

Open **Utils** and choose **Print titles** or **Download .txt**. Both include the entire library in alphabetical order, one title per book, including repeated titles. Library filters do not affect this list.

## Stars, genres and reading status

Click the star beside a book or use **Star** in book details. **Starred** filters the library to your favorites. In **Bulk update**, use **Star selected** or **Unstar selected**. Stars are saved immediately in BookSync’s database and leave EPUBs and reader copies unchanged.

Combine Starred, genre and read status filters with library search. All three filters stay in the URL. In duplicate groups, BookSync shows the entire group when a member matches.

- Open a book and edit **Genres**. Separate genres with semicolons, as in `Travel; Memoir`. BookSync saves each genre as an EPUB subject. It reads existing subject tags on the first launch after upgrading and on import. BookSync groups recognized headings such as “Sci-Fi” and “Science fiction” under **Science Fiction**. Unrecognized subjects stay in metadata history. Import and upgrade leave the EPUB unchanged. You can enter custom genres manually.
- Choose **Mark as read** or **Mark as unread** in book details. All books start unread. Opening a book leaves its status unchanged. Reading status is personal to this library and does not change EPUBs or sync to the reader.
- Use **Bulk update** to mark selected books read or unread immediately. **Edit selected** lets you edit genres for individual books before saving.

### Fill in missing genres

In **Library health**, use **Missing genres** to see affected books. **Fetch missing genres** checks all valid books without genres. The server uses cached, rate-limited Open Library requests. It checks the ISBN edition first and follows its linked work when the edition has only broad or unrecognized subjects. Without a valid ISBN, BookSync requires a single matching English-language work by title and author.

You can close the tab during lookup. The queue survives server restarts. **Cancel lookup** stops remaining books and keeps completed results. Open **Review results** to inspect source headings, edit suggestions and save or dismiss selections by page. Keep the tab open while saving. BookSync records the original subjects in metadata history and writes approved genres to the EPUB. Existing genres are excluded from this queue. Ordinary metadata lookups leave replacements for existing genres unchecked by default.


## Debian service

The example unit assumes a dedicated account and a writable project directory at `/opt/booksync`. Install Node and npm system-wide, accessible to that account. For a first deployment from this checkout, with those paths unused, run:

```sh
sudo useradd --system --user-group --home-dir /var/lib/booksync --shell /usr/sbin/nologin booksync
sudo install -d -o booksync -g booksync /opt/booksync
tar -cf - booksync ui public package.json package-lock.json tsconfig.json index.html requirements.txt run | sudo -u booksync tar -xf - -C /opt/booksync
sudo install -m 0644 booksync.service /etc/systemd/system/booksync.service
sudo systemctl daemon-reload
sudo systemctl enable --now booksync
sudo journalctl -u booksync -f
```

Open `http://<server-ip>:8090` using the server's LAN or Tailscale IP. BookSync has **no login**. Anyone who can reach it can read and edit the library and initiate transfers. Restrict port 8090 to trusted clients with the host firewall. Keep the reader's own server private.

For access through Tailscale Serve only, set `BOOKSYNC_HOST=127.0.0.1` in `/etc/default/booksync`, restart the service, then run `sudo tailscale serve --bg http://127.0.0.1:8090` on the Debian host.

| Variable | Purpose |
| --- | --- |
| `BOOKSYNC_DATA` | Defaults to `./data` locally and `/var/lib/booksync` under systemd |
| `BOOKSYNC_HOST`, `BOOKSYNC_PORT` | Listen address and port |
| `BOOKSYNC_PUBLIC_ORIGIN` | Optional exact browser origin (e.g. `https://books.example.org`) when a reverse proxy rewrites Host |
| `BOOKSYNC_CONTACT` | Optional contact email included in Open Library's User-Agent |
| `BOOKSYNC_METADATA_DEBUG` | Set to `1` to log successful Open Library requests and allowed redirects as well as failures |

BookSync follows HTTPS redirects to Open Library, its cover service, and Internet Archive (including subdomains of `archive.org`). Failed requests log the hostname, HTTP status if available, attempt, reason and retry delay. After four attempts the failure is cached for at least a minute. Run **Look up** again after the displayed wait. To trace successful redirects too, enable metadata debugging in `/etc/default/booksync`, restart BookSync and run `sudo journalctl -u booksync -f`.

The URL tracks the active tab, library health filter and sync preview group. Bookmark `/?tab=health` for Library health or `/?tab=sync&group=device` for Device only. Back and Forward restore the selection.

## Storage and metadata

- Back up the data directory while the service is stopped. The `library/Author/Title/Title.epub` files are portable. A short ID resolves name collisions. Metadata edits replace the file after validation. There is no archive of originals.
- Keep `index.sqlite` for identity, reading status, provenance, jobs and sync decisions. Keep `covers/` for thumbnails. The `copies/` cache can be regenerated. Manage files through BookSync. External filesystem changes are not watched.
- Library uploads skip exact file matches and books with the same title and author, even across editions. Matching ignores case and repeated whitespace. Missing metadata and unknown authors fall back to file matching. Skipped uploads leave the existing EPUB and its metadata intact.
- **Library health → Title capitalization** suggests English title case for English titles and titles with an unknown language. Both “The Soul of a New Machine” and “The Soul Of A New Machine” pass this check. Review intentional spellings before saving. Choose **Use title case** on an individual book or **Bulk update → Review title case** for a selection. This check runs locally.
- **Library health → Possible duplicates** groups books by shared valid ISBN or matching title and author. Search keeps the entire matching group visible. A book can appear in multiple groups, but the book count includes it only once. Open a book to review its metadata before deciding whether to edit or delete it.
- Browser uploads show transferred bytes, file size and estimated time remaining for each file. **Cancel upload** stops the active transfer and skips queued files. Once the server has received a complete file, BookSync lets it finish processing. Each upload is limited to 256 MiB and 512 MiB expanded. Unreadable imports appear in **Library health** and are stored in `invalid/`. Validation checks ZIP integrity, package structure and reading order. It is not a full EPUB specification check.
- Publication dates use `YYYY-MM-DD`, `YYYY-MM` or `YYYY`. Ambiguous dates are left as entered. Language names and ISO codes use short tags where available (`English` and `eng` become `en`). Regional forms such as `pt-BR` stay distinct. Separate multiple languages with commas. BookSync displays normalized values for existing books and writes them to the EPUB on the next metadata edit.
- **Look up** uses the [Open Library API](https://openlibrary.org/developers/api) and [Covers API](https://openlibrary.org/dev/docs/api/covers) on demand. Single and bulk lookups show the same editable comparison. All suggested changes start selected. Uncheck any fields or cover you want to keep unchanged, then save. The persistent queue shares a request budget across all users, spaces starts by at least 1.1 seconds, waits at least 3.1 seconds after ISBN cover requests, honors Retry-After and caches successful lookups for seven days.

**Find ISBN** searches by title and author even when an ISBN is already present. Open a book or use the bulk review to compare editions. **Use ISBN only** proposes just the identifier. **Use all metadata** includes the other metadata and cover when available. Review the changes before saving.

### Bulk metadata updates

In **Library health → Bulk update**, filter or search, then select individual books. **Select all** includes every readable match across all pages, including books without ISBNs. **Select ISBNs on page** includes only books with valid ISBNs on the current page. Selections carry across pages. Enter missing ISBNs directly in the list. Invalid EPUBs cannot be edited.

Choose **Look up selected** for rate-limited Open Library suggestions. Leave the ISBN blank to search by title and author. Find ISBN shows only editions tagged as English, including regional variants. Editions with a cover listed by Open Library appear first across pages. BookSync checks the image when you select an edition. Direct ISBN lookups accept any language. Use **Choose edition** to refine the search, select a work, and compare its editions by publisher, date, language, format, and ISBN. Editions without an ISBN can still supply other metadata.

Choose **Edit selected** to skip lookup. In either workflow, open **Compare & edit fields** to type corrections. All proposed changes start checked, including replacements for manual edits. Uncheck a field across the batch or skip entire books before choosing **Update**. Typed changes are recorded as manual. Accepted suggestions retain their Open Library source.

Keep the tab open. BookSync saves one EPUB at a time and checks for edits made since lookup. Stopping leaves completed saves intact. **Review failed books** selects failures for correction and another lookup.

## Reader sync

1. Open File Transfer on the X3 or X4 Pro and join the same network as the server, or use Calibre Wireless. Select **Reader sync → Discover** or enter the IP from the device. Discovery requires local UDP broadcast. HTTP uses port 80 and WebSocket uploads typically use port 81.
2. Review the inventory. Scans read directory listings only. Progress and time estimates use the folders discovered so far, so totals can grow. **Cancel scan** stops after the current directory request and preserves the previous inventory. A same-size replacement at the same path can escape detection. If no serial is reported, assign a stable DHCP lease because the IP identifies the reader.
3. **Sync missing books** scans again and sends unambiguous additions under `/Books/<initial>/`. Conversions fit JPEG and PNG images within 528 × 792 for X3 or 480 × 800 for X4 Pro, preserving aspect ratio and transparency. Updates are optional and leave the prior copy on the reader. Resolve remaining duplicate files manually. No reader files are automatically deleted.
4. After a disconnect, reconnect and scan. Use **Library health → Retry failed jobs** for failed transfers. Interrupted writes are checked before resending. The service resumes queued files after restart.
5. While travelling, use the reader's hotspot and upload page from your phone. Exit the open hotspot immediately afterward. Once home, scan and review **Device only**. Import, match or ignore each file. Exact copies are held for confirmation without another upload. BookSync uses SHA-256 when supplied, remembers known paths and sizes, and holds filename and folder matches for review. CrossInk normally omits hashes, so a renamed file can go undetected. Only **Import to library** downloads a reader EPUB.

To delete one EPUB, open **Reader sync** while connected and click the trash icon beside the file in **Sync preview**. Check the reader and full path, then confirm **Delete from reader**. This permanently removes that file, even if it is your only copy. Ignored books appear under **Ignored**. Your library is unchanged, so **Sync missing books** can send the book again. BookSync checks the file size and any available hash before deletion and verifies removal afterward. If verification fails, scan again before retrying.

Reader uploads show the prepared file size and an estimate based on bytes acknowledged by the device. On supported CrossInk 2.1.0 builds, **Cancel upload** disconnects at the next acknowledgement while the file is still incomplete. For other firmware, including 1.5.1-x4-pro, **Stop after this file** lets the current EPUB finish and verifies its size. Once a file is fully sent it will finish verification. Both controls clear this reader’s remaining upload queue. Completed files are kept. Choose **Sync missing books** to continue later.

BookSync prepares copies for the last successfully scanned reader. Scan again when switching readers. Each model has its own cache, so switching back reuses prepared copies. With no previous scan, BookSync prepares X4 Pro copies.

## Checks

[GitHub Actions](.github/workflows/tests.yml) runs the production build, Python tests and Chromium checks when a pull request opens, reopens, receives new commits or becomes ready for review. The tests use temporary storage, simulated Open Library responses and mock CrossInk readers on loopback. No physical reader or API key is needed.

Run the same suite locally with Python 3.12 and Node 24.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m playwright install --with-deps --only-shell chromium
npm ci
npm test
```

`npm run build` runs TypeScript checks and Vite in parallel. `npm test` overlaps that build with backend tests and starts Chromium once the build passes. CI uses `npm test -- --ci` to also install Node and Python dependencies concurrently and prepare Chromium while backend tests run.

For backend checks alone, run `python -m unittest discover -v`. The optional `python -m tests.restart` runs the launcher twice and interrupts an upload after the reader stores the file. This separate test needs free loopback ports 80, 81 and 18119 and permission to bind them as an unprivileged user. Do not run it as root.
