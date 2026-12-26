# CrossInk on the Xteink X3 and X4 Pro

The Xteink X3 and X4 Pro are e-ink readers that store EPUBs on an SD card. CrossPoint is open-source reader firmware. CrossInk is a related firmware with a compatible file transfer interface. BookSync targets the [X4 Pro build of CrossInk 1.5.1](https://github.com/uxjulia/CrossInk/releases/tag/v1.5.1) and the [X3/X4 build of CrossInk 2.1.0](https://github.com/uxjulia/CrossInk/releases/tag/v2.1.0). Tests simulate both readers. Hardware verification is pending.

The [firmware status endpoint](https://github.com/uxjulia/CrossInk/blob/v2.1.0/src/network/CrossPointWebServer.cpp) distinguishes X3 from X4 even on shared firmware. BookSync uses the reported model for the image bounds and separates X3 sync records from X4 Pro records even when both use the same IP address. If two readers of the same model lack serial numbers, assign each a stable, distinct IP address.

## Connecting

At home, open **File Transfer → Join a Network** or **Calibre Wireless** on the reader. Both start the same web server. BookSync can speak to it directly from Debian, just as the [CrossPoint Calibre plugin](https://github.com/crosspoint-reader/calibre-plugins) does. Calibre is optional. Leaving transfer mode takes the reader offline.

| Task | CrossInk interface |
| --- | --- |
| Discover | Broadcast `hello` over UDP to port 8134. The reply includes the WebSocket port. Allow manual IP entry if discovery fails. |
| Identify | HTTP port 80, `GET /api/status`. Show model, firmware and IP. The serial can be `Not found`. |
| Inventory | Walk `GET /api/files?path=/` recursively. Entries include names, sizes and directory flags. Standard listings omit hashes. BookSync accepts optional SHA-256 values and never downloads EPUBs while scanning. |
| Explicit deletion | Send one form-encoded `path` to `POST /delete` for a confirmed EPUB. Recheck the parent directory before and after the request. |
| Explicit import | `GET /download?path=…` with a URL-encoded file path. |
| Send | Create missing directories with `POST /mkdir`. Upload one file at a time over WebSocket port 81. |

Send `START:<filename>:<bytes>:<directory>`, wait for `READY`, then send binary chunks. Use `PROGRESS:<received>:<total>` for the UI. Wait for `DONE` and check the destination size. On disconnect or `ERROR`, inspect the destination before retrying.

**Collision handling matters.** The [v1.5.1 WebSocket handler](https://github.com/uxjulia/CrossInk/blob/v1.5.1/src/network/CrossPointWebServer.cpp) rejects existing paths. The [HTTP upload documentation](https://github.com/uxjulia/CrossInk/blob/v1.5.1/docs/webserver-endpoints.md) describes overwriting them. Never retry a collision through HTTP.

The [CrossInk 2.1.0 WebSocket handler](https://github.com/uxjulia/CrossInk/blob/v2.1.0/src/network/CrossPointWebServer.cpp) writes to a staging file, removes it when its client disconnects early and publishes the destination only after syncing and closing the file. BookSync only interrupts incomplete transfers on known staged builds. Other versions finish the current file and verify its size before stopping.

## Away from home

Use [Create Hotspot](https://github.com/uxjulia/CrossInk/blob/v1.5.1/docs/webserver.md) and the reader’s own upload page from a phone. The hotspot is open and the file server is unauthenticated. Use it in a trusted setting and exit immediately afterward. Keep the reader off the public internet. Tailscale provides private access to BookSync on Debian. The server can reconcile manual uploads once the reader reconnects at home.
