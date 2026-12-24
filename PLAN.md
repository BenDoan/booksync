# BookSync implementation plan

A single-user web app for thousands of EPUBs on a Debian home server. The managed library is the source of truth. Sync adds missing books and leaves unfamiliar files alone.

## 1. Prove the connection

Build an independent [CrossInk adapter](docs/crossink.md). Test discovery, manual IP, inventory, download and WebSocket upload in both transfer modes on the X4 Pro. Show connection state, last contact, actionable reconnect instructions and per-file progress. Test collisions, Unicode paths and a disconnect during transfer with disposable books.

## 2. Build the library and reader

- One project and one `./run` script. Build React and TypeScript when inputs change, then exec FastAPI to serve the compiled UI and API. Use systemd for startup, shutdown and restarts. Keep access private over LAN and Tailscale. No Docker.
- Import into `library/Author/Title/Title.epub`. Resolve name collisions with a short stable ID. Keep SQLite, thumbnails and generated copies outside the library. Index search with SQLite FTS5. Paginate queries and load covers lazily.
- Provide a searchable cover grid, book details and an in-browser EPUB reader with chapter navigation. Sandbox book content and block embedded scripts and external requests.

## 3. Correct metadata

- Validate ISBN checksums, normalize to ISBN-13 and show [Open Library](https://openlibrary.org/developers/api) matches and [covers](https://openlibrary.org/dev/docs/api/covers) for approval. Route lookups through one persistent queue. Default to one request per second overall, honor stricter endpoint limits and Retry-After, cache results and combine duplicate requests. Avoid bulk lookups on import.
- Track source, source URL when available, time and previous value per field and cover. Protect manual corrections on refresh. Write approved changes into a temporary EPUB, validate it, then atomically replace the managed file. Keep no original archive.
- Link health dashboard counts to filtered lists of invalid EPUBs, missing covers, missing or invalid ISBNs, duplicate candidates and failed jobs.

## 4. Preview and sync

- Generate one balanced X4 Pro copy in the background. Fit oversized images within 480 × 800, preserve aspect ratio and transparency, and convert photos to grayscale. Cache by library file hash and converter version.
- Track library IDs, file hashes and device paths and sizes. Preview unchanged, missing, outdated, device-only and conflicting books. Label cached previews with scan time. Require a fresh complete inventory before sending.
- **Sync missing books** queues all unambiguous additions. Persist progress between files, recheck interrupted transfers and verify uploaded sizes. Never silently overwrite or delete. Offer updates separately.
- **Travel reconciliation** scans all visible folders on reconnect. Compare unknown files against both library and generated hashes. Offer import, match or ignore. Use ISBN and text similarity to suggest matches for review. Never merge by title alone.

## Acceptance checks

Test with thousands of records, repeated ISBN requests and a systemd restart mid-queue. Open a corrected EPUB in BookSync and an independent reader. In both CrossInk modes, a second sync should upload zero files. A manual phone upload should appear for review exactly once, even if the same book was also added at home.

Reading progress, bookmarks and highlights are out of scope.
