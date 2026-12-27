import { UploadMeter } from "./upload";
import { useState, useEffect } from "react";
import {
  Tablet,
  Trash2,
  RefreshCw,
  ArrowUpFromLine,
  Wifi,
  Search,
  AlertCircle,
} from "lucide-react";
import {
  api,
  Device,
  Library,
  Loading,
  Modal,
  notify,
  readerName,
  Scan,
  useData,
  when,
} from "./common";

type Item = {
  title: string;
  path: string;
  deleteToken?: string;
  author: string;
  id?: string;
  exact?: boolean;
  suggestions?: { id: string; title: string; author: string }[];
};
export const groupNames = {
  missing: "Missing",
  unchanged: "Up to date",
  outdated: "Outdated",
  device: "Device only",
  conflict: "Conflicts",
  ignored: "Ignored",
};
export type Group = keyof typeof groupNames;
type Preview = { scan: Scan; groups: Record<Group, Item[]> };
const feedback = {
  delete: "Deleting from reader…",
  scan: "Connecting to reader…",
  send: "Starting sync…",
  update: "Preparing update…",
  cancel: "Cancelling scan…",
  "cancel-upload": "Stopping upload…",
  import: "Importing…",
  match: "Matching…",
  ignore: "Ignoring…",
};
const completed = {
  import: "Book imported into library",
  match: "Book matched",
  ignore: "Book ignored",
};
type Review = keyof typeof completed;
type Command = keyof typeof feedback;
export function Devices({
  d,
  refresh,
  group,
  tab,
}: {
  d: Device;
  refresh: () => void;
  group: Group;
  tab: (k: Group) => void;
}) {
  const [host, set] = useState(d.scan?.host || ""),
    [pending, setPending] = useState<Command>(),
    [failure, setFailure] = useState(""),
    [item, review] = useState<Item>(),
    [deleting, setDeleting] = useState<{ book: Item; scan: Scan }>(),
    [q, search] = useState(""),
    [version, reload] = useState(0),
    [limit, more] = useState(50);
  useEffect(() => {
    more(50);
    review(undefined);
    setDeleting(undefined);
    search("");
    setFailure("");
  }, [group]);
  const preview = useData<Preview>(
    "preview",
    version + (d.scan?.at || 0) + (d.busy ? 0 : d.done || 0),
  );
  const results = useData<Library>("books?q=" + encodeURIComponent(q));
  const scanning = d.phase === "Scanning" || d.phase === "Cancelling";
  const busy = d.busy || !!pending;
  const stopped = d.phase === "Cancelled" && d.unit === "upload";
  const online = (d.phase === "Ready" || stopped) && !busy;
  const transferring = ["Preparing", "Uploading", "Stopping"].includes(d.phase);
  const finishFile = !!d.size && (!d.can_abort || d.sent === d.size);
  async function command(action: Command, payload: object = {}) {
    if (
      pending ||
      (d.busy && action !== "cancel" && action !== "cancel-upload")
    )
      return;
    setPending(action);
    setFailure("");
    try {
      if (action === "delete" && deleting) {
        await api("device/delete", {
          path: deleting.book.path,
          token: deleting.book.deleteToken,
        });
        setDeleting(undefined);
        notify("Book deleted from reader");
        reload((v) => v + 1);
      } else if (
        action === "import" ||
        action === "match" ||
        action === "ignore"
      ) {
        await api("device/review", { action, path: item?.path, ...payload });
        notify(completed[action]);
        review(undefined);
        search("");
        reload((v) => v + 1);
      } else {
        await api("device/" + action, payload);
      }
      refresh();
    } catch (e) {
      if (item || deleting) setFailure(String(e));
      else notify(String(e));
    } finally {
      setPending(undefined);
    }
  }
  return (
    <>
      <h1>Reader sync</h1>
      <section className="panel device">
        <div className="row">
          <div className="tile">
            <Tablet />
          </div>
          <div>
            <h3>{readerName(d.live)}</h3>
            <small>
              {d.live
                ? "CrossInk " + d.live.version + " · " + d.live.host
                : "Wi-Fi"}
            </small>
          </div>
          <span className={"pill " + (online ? "online" : "")}>{d.phase}</span>
        </div>
        <p>
          Open File Transfer or Calibre Wireless on your reader and join the
          home network.
        </p>
        <div className="row">
          <button
            className="primary"
            disabled={busy}
            onClick={() => command("scan", { host: "" })}
          >
            <Wifi />
            Discover
          </button>
          <input
            placeholder="Reader IP address"
            aria-label="Reader IP address"
            value={host}
            onChange={(e) => set(e.target.value)}
          />
          <button
            disabled={!host || busy}
            onClick={() => command("scan", { host: host.trim() })}
          >
            <RefreshCw />
            Connect & scan
          </button>
        </div>
        {pending && !item && !deleting && (
          <div className="toast">
            <Loading>{feedback[pending]}</Loading>
          </div>
        )}
        <p>Last contact · {when(d.last || d.scan?.at)}</p>
        {d.error && (
          <div className="warning">
            <AlertCircle /> {d.error} · Scan again after resolving the issue.
          </div>
        )}
        {scanning ? (
          <div className="scan-status">
            <div className="between">
              <strong role="status">
                {d.phase === "Cancelling" ? "Cancelling…" : "Scanning"} ·{" "}
                {d.done} of {d.total} {d.unit}
                {d.unit === "folders"
                  ? " known · " + (d.found || 0) + " EPUBs found"
                  : ""}
              </strong>
              <button
                disabled={!!pending || d.phase === "Cancelling"}
                onClick={() => command("cancel")}
              >
                Cancel scan
              </button>
            </div>
            <progress aria-label="Scan progress" value={d.progress} max={1} />
            <small>
              {d.eta == null
                ? "Estimating time…"
                : d.eta < 1
                  ? "Less than a second remaining"
                  : d.eta < 60
                    ? "About " + d.eta + "s remaining"
                    : "About " + Math.ceil(d.eta / 60) + " min remaining"}{" "}
              · {d.file}
            </small>
          </div>
        ) : transferring ? (
          <div className="scan-status">
            <div className="between">
              <strong role="status">
                {d.phase === "Stopping"
                  ? finishFile
                    ? "Finishing current file…"
                    : "Stopping…"
                  : d.phase}{" "}
                · {(d.done ?? 0) + 1} of {d.total}
              </strong>
              {(!finishFile || (d.done ?? 0) + 1 < (d.total ?? 0)) && (
                <button
                  disabled={!!pending || d.phase === "Stopping"}
                  onClick={() => command("cancel-upload")}
                >
                  {finishFile ? "Stop after this file" : "Cancel upload"}
                </button>
              )}
            </div>
            <div>{d.file}</div>
            {d.size ? (
              <UploadMeter
                size={d.size}
                sent={d.sent ?? 0}
                eta={d.eta}
                finishing="Verifying file…"
              />
            ) : (
              <progress aria-label="Preparing EPUB" />
            )}
          </div>
        ) : stopped ? (
          <p role="status">
            Upload stopped · {d.done} of {d.total} completed. Sync missing books
            to continue.
          </p>
        ) : d.busy ? (
          <>
            <p>
              {d.phase} {d.file}{" "}
              {d.total ? " · " + d.done + " of " + d.total : ""}
            </p>
            <progress max={1} value={d.progress || undefined} />
          </>
        ) : d.phase === "Cancelled" ? (
          <p role="status">
            Scan cancelled.{" "}
            {d.scan
              ? "Showing the last complete scan."
              : "Connect again to scan."}
          </p>
        ) : null}
      </section>
      <div className="between">
        <div>
          <h2>Sync preview</h2>
          <small>
            {d.scan
              ? (online ? "Last scan" : "Cached scan") +
                " · " +
                when(d.scan.at) +
                (d.scan.count == null
                  ? ""
                  : " · " + d.scan.count + " EPUBs scanned")
              : "Connect to compare your library and reader."}
          </small>
        </div>
        <button
          className="primary"
          disabled={!online || !preview?.groups.missing.length}
          onClick={() => command("send")}
        >
          <ArrowUpFromLine />
          Sync missing books
        </button>
      </div>
      {!preview && d.scan && (
        <Loading failed={preview === null}>Loading sync preview…</Loading>
      )}
      {preview && d.scan && (
        <>
          <div className="tabs">
            {(Object.keys(groupNames) as Group[]).map((k) => (
              <button
                key={k}
                aria-pressed={group === k}
                className={group === k ? "chosen" : ""}
                onClick={() => tab(k)}
              >
                {groupNames[k]} · {preview.groups[k].length}
              </button>
            ))}
          </div>
          {group === "device" && (
            <p>
              Review files found on the reader. Match links an existing book.
              Only Import downloads the EPUB.
            </p>
          )}
          {group === "conflict" && (
            <p>
              Check for duplicate files on your reader or match a device-only
              book before syncing.
            </p>
          )}
          {preview.groups[group].slice(0, limit).map((r, i) => (
            <div key={i} className="line reader-file">
              <div>
                <b>{r.title}</b>
                <small>
                  {r.author && r.author + " · "}
                  {r.path}
                </small>
              </div>
              {group === "device" && (
                <button
                  disabled={busy}
                  onClick={() => {
                    setFailure("");
                    review(r);
                  }}
                >
                  Review
                </button>
              )}
              {group === "outdated" && (
                <button
                  disabled={!online}
                  onClick={() => command("update", { id: r.id })}
                >
                  Send updated copy
                </button>
              )}
              {r.deleteToken && (
                <button
                  className="icon delete-book"
                  disabled={!online}
                  aria-label={`Delete ${r.path} from reader`}
                  title="Delete from reader"
                  onClick={() => {
                    setFailure("");
                    setDeleting({ book: r, scan: preview.scan });
                  }}
                >
                  <Trash2 />
                </button>
              )}
            </div>
          ))}
          {!preview.groups[group].length && <p>No books in this group.</p>}
          {preview.groups[group].length > limit && (
            <button onClick={() => more(limit + 50)}>Show more</button>
          )}
        </>
      )}
      {deleting && (
        <Modal busy={!!pending} close={() => setDeleting(undefined)}>
          <h2>Delete from reader?</h2>
          <p>
            Permanently delete <strong>{deleting.book.title}</strong> from{" "}
            {readerName(deleting.scan)} ({deleting.scan.host})?
          </p>
          <p className="delete-path">{deleting.book.path}</p>
          <p>
            This may be the only copy. Your BookSync library stays unchanged. If
            the book is in your library, Sync missing books can send it again.
          </p>
          {failure && (
            <p role="alert" className="warning">
              {failure}
            </p>
          )}
          <footer>
            <button disabled={!!pending} onClick={() => setDeleting(undefined)}>
              Cancel
            </button>
            <button
              className="danger"
              disabled={!online || deleting.scan.at !== d.scan?.at}
              onClick={() => command("delete")}
            >
              <Trash2 />
              {pending === "delete" ? feedback.delete : "Delete from reader"}
            </button>
          </footer>
        </Modal>
      )}
      {item && (
        <Modal busy={!!pending} close={() => review(undefined)}>
          <h2>{item.title}</h2>
          <p>{item.path}</p>
          {failure && (
            <p className="warning" role="alert">
              {failure}
            </p>
          )}
          {pending && (
            <div className="review-progress">
              <Loading>
                {feedback[pending]} {item.title}
              </Loading>
              <progress aria-label={feedback[pending]} />
            </div>
          )}
          <div className="row">
            <button
              disabled={!online}
              className="primary"
              onClick={() => command("import")}
            >
              {pending === "import" ? "Importing…" : "Import to library"}
            </button>
            <button disabled={busy} onClick={() => command("ignore")}>
              Ignore
            </button>
          </div>
          <h3>Match to a library book</h3>
          {item.suggestions?.map((v) => (
            <div key={v.id} className="line">
              {v.title} · {v.author} ·{" "}
              {item.exact ? "Exact match" : "Suggested"}
              <button
                disabled={busy}
                onClick={() => command("match", { id: v.id })}
              >
                Match
              </button>
            </div>
          ))}
          <label className="row">
            <Search />
            <input
              type="search"
              aria-label="Find a book"
              disabled={busy}
              placeholder="Find a book"
              value={q}
              onChange={(e) => search(e.target.value)}
            />
          </label>
          {!results && (
            <Loading failed={results === null}>Finding books…</Loading>
          )}
          {results?.books.map((b) => (
            <div className="line" key={b.id}>
              {b.title} · {b.author}
              <button
                disabled={busy}
                onClick={() => command("match", { id: b.id })}
              >
                Match
              </button>
            </div>
          ))}
        </Modal>
      )}
    </>
  );
}
