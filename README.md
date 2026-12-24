# BookSync

BookSync is a personal web library for DRM-free EPUBs. One FastAPI process serves the React app, indexes books with SQLite FTS5, prepares X3 and X4 Pro copies and talks directly to [CrossInk](docs/crossink.md). See the [implementation plan](PLAN.md).

## Run locally

Use Python 3.11+ with venv and SQLite FTS5, Bash, and Node.js 22.12+ with npm. On Debian, install `python3-venv` and check the Node version available in your release. From this directory run:

```sh
./run
```

The script creates a virtual environment, installs locked dependencies, builds the frontend and starts the app on 127.0.0.1 port 8090. The first build requires internet access. Subsequent launches check input hashes. Run one instance per data directory so there is a single owner of device and lookup queues.

Use **Add books** or drop one or more EPUBs onto the page. Open a cover to read chapters, download the managed EPUB or edit its metadata. The browser reader displays text and local raster images with simplified formatting. Scripts, external content and publisher styles are excluded. Reading state is outside this version's scope.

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

The service defaults to loopback. To reach it over your tailnet, use Tailscale Serve on the Debian host with `sudo tailscale serve --bg http://127.0.0.1:8090`. For direct LAN access, set `BOOKSYNC_HOST` to the server's private LAN IP in `/etc/default/booksync` and restrict access with the host firewall. Restart the unit after changes. The app has **no login**. Anyone who can reach it can read and edit the library and initiate transfers. Limit access to trusted clients. Keep the reader's own server private.

| Variable | Purpose |
| --- | --- |
| `BOOKSYNC_DATA` | Defaults to `./data` locally and `/var/lib/booksync` under systemd |
| `BOOKSYNC_HOST`, `BOOKSYNC_PORT` | Listen address and port |
| `BOOKSYNC_PUBLIC_ORIGIN` | Optional exact browser origin (e.g. `https://books.example.org`) when a reverse proxy rewrites Host |
| `BOOKSYNC_CONTACT` | Optional contact email included in Open Library's User-Agent |

## Storage and metadata

- Back up the data directory while the service is stopped. The `library/Author/Title/Title.epub` files are portable. A short ID resolves name collisions. Metadata edits replace the file after validation. There is no archive of originals.
- Keep `index.sqlite` for identity, provenance, jobs and sync decisions. Keep `covers/` for thumbnails. The `copies/` cache can be regenerated. Manage files through BookSync. External filesystem changes are not watched.
- Each upload is limited to 256 MiB and 512 MiB expanded. Unreadable imports appear in **Library health** and are stored in `invalid/`. Validation checks ZIP integrity, package structure and reading order. It is not a full EPUB specification check.
- **Look up** uses the [Open Library API](https://openlibrary.org/developers/api) and [Covers API](https://openlibrary.org/dev/docs/api/covers) on demand. All suggestions start selected. Uncheck any fields or cover you want to keep unchanged, then save. The persistent queue shares a request budget across all users, spaces starts by at least 1.1 seconds, waits at least 3.1 seconds after ISBN cover requests, honors Retry-After and caches successful lookups for seven days.

### Bulk metadata updates

In **Library health → Bulk update**, filter or search, then select individual books. **Select all** includes every readable match across all pages, including books without ISBNs. **Select ISBNs on page** includes only books with valid ISBNs on the current page. Selections carry across pages. Enter missing ISBNs directly in the list. Invalid EPUBs cannot be edited.

Choose **Look up selected** for rate-limited Open Library suggestions. Leave the ISBN blank to search by title and author. Use **Choose edition** to refine the search, select a work, and compare its editions by publisher, date, language, format, and ISBN. Only **Use edition** loads suggestions for that edition. Editions without an ISBN can still supply other metadata.

Choose **Edit selected** to skip lookup. In either workflow, open **Compare & edit fields** to type corrections. All proposed changes start checked, including replacements for manual edits. Uncheck a field across the batch or skip entire books before choosing **Update**. Typed changes are recorded as manual. Accepted suggestions retain their Open Library source.

Keep the tab open. BookSync saves one EPUB at a time and checks for edits made since lookup. Stopping leaves completed saves intact. **Review failed books** selects failures for correction and another lookup.

## Reader sync

1. Open File Transfer on the X3 or X4 Pro and join the same network as the server, or use Calibre Wireless. Select **Reader sync → Discover** or enter the IP from the device. Discovery requires local UDP broadcast. HTTP uses port 80 and WebSocket uploads typically use port 81.
2. Review the inventory. The first scan downloads unfamiliar EPUBs for matching. Later scans reuse path and size for efficiency. A same-size replacement at the same path can escape detection. If no serial is reported, assign a stable DHCP lease because the IP identifies the reader.
3. **Sync missing books** scans again and sends unambiguous additions under `/Books/<initial>/`. Conversions fit JPEG and PNG images within 528 × 792 for X3 or 480 × 800 for X4 Pro, preserving aspect ratio and transparency. Updates are optional and leave the prior copy on the reader. Resolve remaining duplicate files manually. No reader files are automatically deleted.
4. After a disconnect, reconnect and scan. Use **Library health → Retry failed jobs** for failed transfers. Interrupted writes are checked before resending. The service resumes queued files after restart.
5. While travelling, use the reader's hotspot and upload page from your phone. Exit the open hotspot immediately afterward. Once home, scan and review **Device only**. Import, match or ignore each file. Exact copies are held for confirmation without another upload. ISBN and text similarity are suggestions.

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

For backend checks alone, run `python -m unittest discover -v`. The optional `python -m tests.restart` runs the launcher twice and interrupts an upload after the reader stores the file. This separate test needs free loopback ports 80, 81 and 18119 and permission to bind them as an unprivileged user. Do not run it as root.
