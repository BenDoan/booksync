import { Utils } from "./utils";
import { GenreFetch } from "./genres";
import { useLibraryUpload } from "./upload";
import { useEffect, useState, useRef } from "react";
import { createRoot } from "react-dom/client";
import {
  LibraryBig,
  Wrench,
  Star,
  WifiOff,
  Trash2,
  ListChecks,
  HeartPulse,
  Tablet,
  Plus,
  Search,
  LayoutGrid,
  List,
  ChevronLeft,
  ChevronRight,
  ArrowRight,
  ArrowUpDown,
  UploadCloud,
  CheckCircle2,
  RefreshCw,
  X,
  Menu,
  BookMarked,
} from "lucide-react";
import "@fontsource-variable/dm-sans";
import "@fontsource/newsreader/500.css";
import "./style.css";
import {
  StarButton,
  readerName,
  diskSize,
  type Volume,
  Loading,
  Cover,
  Device,
  Library,
  api,
  useData,
  useReconnecting,
  labels,
  notify,
} from "./common";
import { Devices, groupNames, type Group } from "./device";
import { BulkUpdate } from "./bulk";
import { BookModal } from "./book";

type Health = {
  jobs: { kind: string; ref: string; error: string }[];
  total: number;
  ready: number;
} & Record<string, number>;
const storageCategories = [
  ["library", "Library EPUBs", "#18614f"],
  ["copies", "Reader copies", "#db9a3f"],
  ["covers", "Covers", "#778fb3"],
  ["other", "Database and other files", "#ad7461"],
] as const;

type StorageUsage = Record<
  (typeof storageCategories)[number][0] | "total",
  number
> & {
  largest: (Pick<Volume, "id" | "cover" | "title" | "author"> & {
    file_size: number;
  })[];
};

function DiskUsage({
  version,
  open,
}: {
  version: number;
  open: (id: string) => void;
}) {
  const usage = useData<StorageUsage>("health/storage", version, 60000);
  return (
    <>
      <section className="panel storage" aria-label="Size on disk">
        <div className="row">
          <strong>Size on disk</strong>
          {usage ? (
            <b>{diskSize(usage.total)}</b>
          ) : usage === null ? (
            "Unavailable"
          ) : (
            "Calculating…"
          )}
        </div>
        {usage && (
          <>
            <div className="storage-bar" aria-hidden="true">
              {storageCategories.map(([key, , color]) => (
                <span
                  key={key}
                  style={{ flexGrow: usage[key], background: color }}
                />
              ))}
            </div>
            <div className="storage-legend">
              {storageCategories.map(([key, label, color]) => (
                <div key={key}>
                  <span style={{ background: color }} />
                  {label}
                  <b>{diskSize(usage[key])}</b>
                </div>
              ))}
            </div>
          </>
        )}
      </section>
      {usage && (
        <section className="panel largest" aria-label="Largest books">
          <h2>Largest books</h2>
          {usage.largest.length ? (
            <ol className="list">
              {usage.largest.map((book, index) => (
                <li key={book.id}>
                  <button className="volume" onClick={() => open(book.id)}>
                    <small>{index + 1}</small>
                    <Cover b={book} />
                    <div className="largest-title">
                      <b>{book.title}</b>
                      <small>{book.author}</small>
                    </div>
                    <strong>{diskSize(book.file_size)}</strong>
                  </button>
                </li>
              ))}
            </ol>
          ) : (
            <p>No library EPUBs yet.</p>
          )}
        </section>
      )}
    </>
  );
}

function Illustration() {
  return (
    <svg viewBox="0 0 330 185" width="295" aria-hidden="true">
      <circle cx="163" cy="86" r="78" fill="#e4eee6" />
      <circle cx="208" cy="45" r="24" fill="#eab760" />
      <path
        d="M75 145 Q13 67 48 76 Q67 76 75 145M70 145Q18 147 25 126Q33 113 70 145M256 151 Q297 63 307 90 Q310 111 256 151M260 152Q308 120 307 143Q304 155 260 152"
        fill="#9ebfb0"
      />
      <path
        d="M257 148Q265 89 285 59M274 82Q253 43 269 44Q281 47 274 82M279 73Q308 37 308 56Q304 68 279 73"
        stroke="#357064"
        strokeWidth="3"
        fill="#357064"
      />
      <ellipse cx="163" cy="162" rx="144" ry="6" fill="#d7e1d9" />
      {[
        ["#214f48", 69, 133, 184],
        ["#d97a50", 85, 103, 155],
        ["#daa444", 60, 74, 177],
      ].map(([c, x, y, w], i) => (
        <g
          key={i}
          transform={`translate(${x},${y}) rotate(${i === 2 ? -5 : 0})`}
        >
          <rect width={w} height="29" rx="8" fill={String(c)} />
          <path d={`M${w} 4h-54q-10 11 0 21h54`} fill="#fff6de" />
          <path d={`M${w} 10h-46m0 8h46`} stroke="#dfcfaf" />
          <path
            d="M18 1v27m4-27v27m58-14h19"
            stroke="#f5ddac"
            strokeWidth="2"
          />
        </g>
      ))}
      <path fill="#2f7667" d="M202 83l15-1v35l-8-7-7 8z" />
      <path
        d="M96 35h16m-8-8v16M56 58h10m-5-5v10M244 20h10m-5-5v10"
        stroke="#d98b47"
        strokeWidth="3"
      />
    </svg>
  );
}
const tabs = {
  library: "Library",
  health: "Library health",
  sync: "Reader sync",
  utils: "Utils",
} as const;
type View = (typeof tabs)[keyof typeof tabs];
function readRoute() {
  const params = new URLSearchParams(location.search);
  const key = params.get("tab") || "library";
  const view = Object.hasOwn(tabs, key)
    ? tabs[key as keyof typeof tabs]
    : tabs.library;
  const group = params.get("group") || "missing";
  const status = params.get("status");
  const scope = params.get("scope") || "";
  return {
    view,
    group:
      view === tabs.sync && Object.hasOwn(groupNames, group)
        ? (group as Group)
        : ("missing" as Group),
    starred: view === tabs.library && params.get("starred") === "true",
    genre: view === tabs.library ? params.get("genre") || "" : "",
    status:
      view === tabs.library && (status === "read" || status === "unread")
        ? status
        : "",
    scope: view === tabs.library && Object.hasOwn(labels, scope) ? scope : "",
  };
}
function PageCount({ book }: { book: Volume }) {
  return (
    <small>
      {book.pages == null
        ? "Page count unavailable"
        : `${book.estimated ? "≈ " : ""}${book.pages.toLocaleString()} ${book.pages === 1 ? "page" : "pages"}`}
    </small>
  );
}

function ReadMark({ book }: { book: Volume }) {
  if (!book.has_read) return null;
  return (
    <span className="read-mark">
      <CheckCircle2 size={13} /> Read
    </span>
  );
}

function App() {
  const [{ view, scope, group, genre, status, starred }, navigate] =
    useState(readRoute);
  const [retrying, retryPending] = useState(false);
  const [q, search] = useState(""),
    [sort, order] = useState("recent"),
    [page, setPage] = useState(0),
    [list, toggle] = useState(false);
  const [version, reload] = useState(0),
    [bulk, setBulk] = useState(false),
    [id, open] = useState(""),
    [deleteId, setDeleteId] = useState(""),
    [msg, say] = useState(""),
    [drag, drop] = useState(false),
    [menu, expand] = useState(false);
  const input = useRef<HTMLInputElement>(null),
    query = useRef<HTMLInputElement>(null);
  const refresh = () => reload((v) => v + 1);
  const reconnecting = useReconnecting();
  const device = useData<Device>("device", version, 1200);
  const health = useData<Health>("health", version, 5000, true);
  const genres = useData<string[]>("genres", version);
  function filter(key: "genre" | "status" | "starred", value: string) {
    const url = new URL(location.href);
    if (value) url.searchParams.set(key, value);
    else url.searchParams.delete(key);
    history.pushState(null, "", url);
    navigate(readRoute());
    setPage(0);
  }
  const byPages = sort === "pages" || sort === "pages_desc";
  const [pageRevision, updatePages] = useState(0);
  const data = useData<Library>(
    "books?" +
      new URLSearchParams({
        q,
        scope,
        genre,
        status,
        starred: String(starred),
        page: String(page),
        sort,
        grouped: String(scope === "duplicates"),
      }),
    version + (health?.ready || 0) + pageRevision,
  );
  useEffect(() => {
    if (!data?.pages_pending || view !== tabs.library) return;
    const timer = window.setTimeout(() => updatePages((n) => n + 1), 2000);
    return () => window.clearTimeout(timer);
  }, [data, view]);
  const bulkButton = (
    <button className="primary" onClick={() => setBulk(true)}>
      <ListChecks />
      Bulk update
    </button>
  );
  const pages =
    data?.group_count !== undefined
      ? Math.ceil(data.group_count / 12)
      : Math.ceil((data?.total || 0) / 48);
  useEffect(() => {
    if (page && data && data.books.length === 0 && page >= pages)
      setPage(Math.max(0, pages - 1));
  }, [data, page, pages]);
  function change(v: View, k = "", nextGroup: Group = group) {
    const url = new URL(location.href);
    const key = Object.entries(tabs).find(([, name]) => name === v)![0];
    url.searchParams.set("tab", key);
    url.searchParams.delete("genre");
    url.searchParams.delete("status");
    url.searchParams.delete("starred");
    if (k) url.searchParams.set("scope", k);
    else url.searchParams.delete("scope");
    if (v === tabs.sync) url.searchParams.set("group", nextGroup);
    else url.searchParams.delete("group");
    if (url.href !== location.href) history.pushState(null, "", url);
    navigate(readRoute());
    if (v === view && v === tabs.sync) {
      expand(false);
      return;
    }
    resetView();
  }
  function resetView() {
    setPage(0);
    search("");
    expand(false);
    window.scrollTo(0, 0);
  }
  useEffect(() => {
    let t: number;
    const handle = (e: Event) => {
      say((e as CustomEvent).detail);
      clearTimeout(t);
      t = window.setTimeout(() => say(""), 5500);
    };
    function key(e: KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.key === "k") {
        e.preventDefault();
        query.current?.focus();
      }
    }
    function restore() {
      navigate(readRoute());
      resetView();
      open("");
      setBulk(false);
    }
    window.addEventListener("popstate", restore);
    window.addEventListener("notice", handle);
    window.addEventListener("keydown", key);
    return () => {
      window.removeEventListener("popstate", restore);
      window.removeEventListener("notice", handle);
      window.removeEventListener("keydown", key);
      clearTimeout(t);
    };
  }, []);
  async function retryJobs() {
    retryPending(true);
    try {
      await api("retry", {});
      refresh();
      notify("Failed jobs queued for retry");
    } catch (e) {
      notify(String(e));
    } finally {
      retryPending(false);
    }
  }
  const { upload, add } = useLibraryUpload(() => {
    refresh();
    change("Library");
  });
  const select = () => input.current?.click();
  const nav = [
    [tabs.library, LibraryBig],
    [tabs.health, HeartPulse],
    [tabs.sync, Tablet],
    [tabs.utils, Wrench],
  ] as const;
  const online = !!device?.live;
  return (
    <div
      className="app"
      onDragOver={(e) => {
        e.preventDefault();
        drop(true);
      }}
      onDrop={(e) => {
        e.preventDefault();
        drop(false);
        if (!upload) add(e.dataTransfer.files);
      }}
    >
      <aside className={menu ? "show" : ""}>
        <div className="brand">
          <BookMarked size={30} />
          BookSync
          <button className="mobile icon" onClick={() => expand(false)}>
            <X />
          </button>
        </div>
        <nav>
          {nav.map(([v, I]) => (
            <button
              key={v}
              onClick={() => change(v)}
              aria-current={view === v ? "page" : undefined}
              className={view === v ? "active" : ""}
            >
              <I />
              {v}
              {v === "Library" && <small>{health?.total || 0}</small>}
            </button>
          ))}
        </nav>
        <div className="sidebottom">
          <button onClick={() => change("Reader sync")}>
            <Tablet />
            <div>
              {readerName(device?.live)}
              <small>
                <i className={online ? "live" : ""} />
                {device?.phase || "Offline"}
              </small>
            </div>
            <ChevronRight />
          </button>
        </div>
      </aside>
      <div className="content">
        <div className="top">
          <button
            className="mobile icon"
            onClick={() => expand(true)}
            aria-label="Open menu"
          >
            <Menu />
          </button>
          <label className="search">
            <Search />
            <input
              ref={query}
              aria-label="Search title, author, or ISBN"
              type="search"
              placeholder="Search title, author, or ISBN"
              value={q}
              onChange={(e) => {
                if (view !== "Library") change("Library");
                search(e.target.value);
                setPage(0);
              }}
            />
            {q ? (
              <button
                aria-label="Clear"
                className="icon"
                onClick={() => search("")}
              >
                <X />
              </button>
            ) : (
              <kbd>⌘ K</kbd>
            )}
          </label>
          <input
            type="file"
            accept=".epub"
            multiple
            hidden
            ref={input}
            onChange={(e) => {
              if (e.target.files?.length) add(e.target.files);
              e.target.value = "";
            }}
          />
          <button className="primary" onClick={select} disabled={!!upload}>
            <Plus />
            Add books
          </button>
        </div>
        <main>
          {reconnecting && (
            <div className="connection-notice" role="status">
              <WifiOff aria-hidden />
              <span>
                <strong>Can’t reach the BookSync server.</strong> Retrying
                automatically…
              </span>
            </div>
          )}
          {view === "Reader sync" && !device && !reconnecting && (
            <Loading failed={device === null}>Loading reader…</Loading>
          )}
          {view === "Library health" && !health && (
            <Loading failed={health === null}>Loading library health…</Loading>
          )}
          {view === "Library" && (
            <>
              <div className="between">
                <div className="row">
                  <h1>{labels[scope] || "Library"}</h1>
                  <span className="count">
                    {data ? (
                      data.total + (data.total === 1 ? " book" : " books")
                    ) : (
                      <Loading failed={data === null}>Loading books…</Loading>
                    )}
                  </span>
                  {scope && (
                    <button
                      className="icon"
                      aria-label="Remove filter"
                      onClick={() => change("Library")}
                    >
                      <X />
                    </button>
                  )}
                </div>
                <div className="row controls">
                  <label className="sort">
                    <ArrowUpDown />
                    <select
                      aria-label="Sort"
                      value={sort}
                      onChange={(e) => {
                        order(e.target.value);
                        setPage(0);
                      }}
                    >
                      <option value="recent">Recently added</option>
                      <option value="title">Title</option>
                      <option value="author">Author</option>
                      <option value="pages">Fewest pages</option>
                      <option value="pages_desc">Most pages</option>
                    </select>
                  </label>
                  <div className="switch">
                    <button
                      aria-label="Grid view"
                      className={!list ? "chosen" : ""}
                      onClick={() => toggle(false)}
                    >
                      <LayoutGrid />
                    </button>
                    <button
                      aria-label="List view"
                      className={list ? "chosen" : ""}
                      onClick={() => toggle(true)}
                    >
                      <List />
                    </button>
                  </div>
                </div>
              </div>
              <div className="row library-filters">
                <select
                  aria-label="Genre"
                  value={genre}
                  onChange={(e) => filter("genre", e.target.value)}
                >
                  <option value="">All genres</option>
                  {genre && !genres?.includes(genre) && (
                    <option value={genre}>{genre}</option>
                  )}
                  {genres?.map((name) => (
                    <option key={name} value={name}>
                      {name}
                    </option>
                  ))}
                </select>
                <select
                  aria-label="Read status"
                  value={status}
                  onChange={(e) => filter("status", e.target.value)}
                >
                  <option value="">All books</option>
                  <option value="unread">Unread</option>
                  <option value="read">Read</option>
                </select>
                <button
                  className="star-filter"
                  aria-pressed={starred}
                  onClick={() => filter("starred", starred ? "" : "true")}
                >
                  <Star fill={starred ? "currentColor" : "none"} />
                  Starred
                </button>
                {scope !== "invalid" && bulkButton}
              </div>
              {!!data?.pages_pending && (
                <p role="status">
                  Counting pages across the library ·{" "}
                  {data.pages_pending.toLocaleString()} remaining. Results
                  update automatically.
                </p>
              )}
              {scope === "capitalization" && !!data?.total && (
                <p>
                  Open a book to see its suggested title, or use Bulk update to
                  review several at once. English title case may differ from an
                  author’s preferred spelling.
                </p>
              )}
              {data &&
                !data.total &&
                (!scope && !genre && !status && !starred && !q ? (
                  <button className="empty" onClick={select}>
                    <Illustration />
                    <h2>Start your library</h2>
                    <p>
                      Drop EPUB files here or choose books from your computer.
                    </p>
                    <span className="btn">
                      <UploadCloud />
                      Choose EPUBs
                    </span>
                  </button>
                ) : (
                  <p>No books match this filter.</p>
                ))}
              {data?.groups ? (
                <>
                  {!!data.group_count && (
                    <p>
                      {data.group_count}{" "}
                      {data.group_count === 1 ? "match group" : "match groups"}{" "}
                      · Open a book to review it. A book can appear in more than
                      one group.
                    </p>
                  )}
                  {data.groups.map(({ reasons, books }) => (
                    <section
                      className="duplicate-group"
                      key={reasons.join() + books[0].id}
                    >
                      <div className="row">
                        <strong>
                          {reasons.length === 2
                            ? "Same ISBN, title and author"
                            : reasons[0] === "ISBN"
                              ? "Same ISBN"
                              : "Same title and author"}
                        </strong>
                        <span className="count">{books.length} books</span>
                      </div>
                      <div className={list ? "list" : "grid"}>
                        {books.map((b) => (
                          <div className="library-book" key={b.id}>
                            {" "}
                            <button
                              className="volume"

                              onClick={() => open(b.id)}
                            >
                              <Cover b={b} />
                              <div>
                                <b>{b.title}</b>
                                <small>{b.author}</small>
                                {byPages && <PageCount book={b} />}
                                <ReadMark book={b} />
                                <small>
                                  {[b.publisher, b.date]
                                    .filter(Boolean)
                                    .join(" · ")}
                                </small>
                                <small>
                                  {b.isbn ? "ISBN " + b.isbn : "No ISBN"}
                                </small>
                                <small className="duplicate-file">
                                  {b.path.split("/").pop()}
                                </small>
                              </div>
                            </button>
                            <StarButton book={b} refresh={refresh} />
                            {list && (
                              <button
                                className="icon delete-book"
                                title="Delete book"
                                aria-label={`Delete ${b.title} by ${b.author}`}
                                onClick={() => setDeleteId(b.id)}
                              >
                                <Trash2 />
                              </button>
                            )}
                          </div>
                        ))}
                      </div>
                    </section>
                  ))}
                </>
              ) : (
                <div className={list ? "list" : "grid"}>
                  {data?.books.map((b) => (
                    <div className="library-book" key={b.id}>
                      {" "}
                      <button
                        className="volume"

                        onClick={() => open(b.id)}
                      >
                        <Cover b={b} />
                        <div>
                          <b>{b.title}</b>
                          <small>{b.author}</small>
                          {byPages && <PageCount book={b} />}
                          <ReadMark book={b} />
                          {b.invalid && (
                            <span className="warning">Invalid EPUB</span>
                          )}
                        </div>
                        {list && <small>{b.isbn}</small>}
                        {list && b.copy && <CheckCircle2 />}
                      </button>
                      <StarButton book={b} refresh={refresh} />
                      {list && (
                        <button
                          className="icon delete-book"
                          title="Delete book"
                          aria-label={`Delete ${b.title} by ${b.author}`}
                          onClick={() => setDeleteId(b.id)}
                        >
                          <Trash2 />
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              )}
              {pages > 1 && (
                <footer>
                  <button
                    disabled={!page}
                    onClick={() => {
                      setPage(page - 1);
                      window.scrollTo(0, 0);
                    }}
                  >
                    <ChevronLeft />
                    Previous
                  </button>
                  {page + 1} / {pages}
                  <button
                    disabled={page + 1 >= pages}
                    onClick={() => {
                      setPage(page + 1);
                      window.scrollTo(0, 0);
                    }}
                  >
                    Next
                    <ChevronRight />
                  </button>
                </footer>
              )}
            </>
          )}
          {view === "Library health" && health && (
            <>
              <div className="between">
                <h1>Library health</h1>
                {bulkButton}
              </div>
              <p>
                {health.total} books · {health.ready} prepared for{" "}
                {device?.live ? readerName(device.live) : "your reader"}
              </p>
              <div className="metrics">
                {Object.entries(labels).map(([k, v]) => (
                  <button key={k} onClick={() => change("Library", k)}>
                    <span>{v}</span>
                    <h2>{health[k]}</h2>
                    <ArrowRight />
                  </button>
                ))}
              </div>
              <GenreFetch missing={health.missing_genres} refresh={refresh} />
              <DiskUsage version={version} open={open} />
              {!!health.jobs.length && (
                <>
                  <div className="between">
                    <h2>Failed jobs</h2>
                    <button disabled={retrying} onClick={retryJobs}>
                      <RefreshCw className={retrying ? "spin" : ""} />
                      {retrying ? "Retrying…" : "Retry failed jobs"}
                    </button>
                  </div>
                  {health.jobs.map((j) => (
                    <button
                      key={j.kind + j.ref}
                      className="line"
                      onClick={() => open(j.ref)}
                    >
                      {j.kind} · {j.error}
                    </button>
                  ))}
                </>
              )}
            </>
          )}
          {view === tabs.utils && <Utils version={version} />}
          {view === "Reader sync" && device && (
            <Devices
              d={device}
              refresh={refresh}
              group={group}
              tab={(k) => change("Reader sync", "", k)}
            />
          )}
        </main>
      </div>
      {bulk && (
        <BulkUpdate
          genre={genre}
          status={status}
          starred={starred}
          initialScope={scope}
          initialQuery={q}
          close={() => setBulk(false)}
          refresh={refresh}
        />
      )}
      {deleteId && (
        <BookModal
          deleteOnly
          id={deleteId}
          close={() => setDeleteId("")}
          refresh={refresh}
        />
      )}
      {id && <BookModal id={id} close={() => open("")} refresh={refresh} />}
      {drag && (
        <div className="drop" onDragLeave={() => drop(false)}>
          Drop EPUBs to import
        </div>
      )}
      {upload ||
        (msg && (
          <div className="toast" role="status">
            {msg}
          </div>
        ))}
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
