import { useEffect, useState } from "react";
import { Search } from "lucide-react";
import {
  WorkResults,
  EditionResults,
  searchWorks,
  listEditions,
  lookupMetadata,
  Match,
} from "./metadata";

type Props = {
  book: { title: string; author: string };
  results?: WorkResults;
  selected?: string;
  disabled: boolean;
  choose: (id: string, match: Match) => void;
};

export function EditionPicker({
  book,
  results,
  selected,
  disabled,
  choose,
}: Props) {
  const [title, setTitle] = useState(book.title);
  const [author, setAuthor] = useState(
    book.author === "Unknown" ? "" : book.author,
  );
  const [works, setWorks] = useState(results);
  const [workPage, setWorkPage] = useState(1);
  const [work, setWork] = useState(results?.works[0]?.id || "");
  const [page, setPage] = useState(1);
  const [options, setOptions] = useState<EditionResults>();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState("");
  const [retry, reload] = useState(0);
  const [open, expand] = useState(false);
  // Use edits made in the book form before the first search.
  useEffect(() => {
    if (!open && !works) {
      setTitle(book.title);
      setAuthor(book.author === "Unknown" ? "" : book.author);
    }
  }, [book.title, book.author]);
  const [request] = useState(() => new AbortController());
  useEffect(() => () => request.abort(), [request]);

  useEffect(() => {
    if (!open || !work) return;
    const ctl = new AbortController();
    setOptions(undefined);
    setLoading("Loading editions…");
    setError("");
    listEditions(work, page, ctl.signal)
      .then((data) => {
        if (!ctl.signal.aborted) setOptions(data);
      })
      .catch((e) => {
        if (!ctl.signal.aborted) setError(e.message);
      })
      .finally(() => {
        if (!ctl.signal.aborted) setLoading("");
      });
    return () => ctl.abort();
  }, [open, work, page, retry]);

  async function search(next: number) {
    setError("");
    setLoading("Searching…");
    try {
      const found = await searchWorks(title, author, next, request.signal);
      setWorks(found);
      setWorkPage(next);
      setWork(found.works[0]?.id || "");
      setOptions(undefined);
      setPage(1);
      reload((n) => n + 1);
    } catch (e) {
      setError(String(e));
    } finally {
      setLoading("");
    }
  }
  async function select(id: string, isbnOnly = false) {
    setError("");
    setLoading("Loading edition…");
    try {
      const match = await lookupMetadata(id, request.signal);
      if (!request.signal.aborted) {
        if (isbnOnly && !match.fields.isbn)
          throw Error("This edition has no usable ISBN.");
        choose(
          id,
          isbnOnly
            ? { url: match.url, fields: { isbn: match.fields.isbn }, cover: "" }
            : match,
        );
        expand(false);
      }
    } catch (e) {
      setError(String(e));
    } finally {
      setLoading("");
    }
  }
  const active = disabled || !!loading;
  return (
    <div className="edition-picker">
      <button
        disabled={active}
        onClick={() => {
          if (!open && !works && title.trim()) search(1);
          expand(!open);
        }}
        aria-expanded={open}
      >
        {open
          ? "Hide editions"
          : selected
            ? "Change edition"
            : results
              ? "Choose edition"
              : "Find ISBN"}
      </button>
      <small>
        {selected
          ? "Selected · " + selected
          : works?.works.length
            ? works.works[0].title + " · " + works.works[0].author
            : works
              ? "No English matches on this page."
              : "Search English editions by title and author"}
      </small>
      {open && (
        <>
          <small>Showing English editions only.</small>
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault();
              if (!active && title.trim()) search(1);
            }}
          >
            <input
              aria-label="Search title"
              placeholder="Book title"
              disabled={active}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
            <input
              aria-label="Search author"
              placeholder="Author (optional)"
              disabled={active}
              value={author}
              onChange={(e) => setAuthor(e.target.value)}
            />
            <button disabled={active || !title.trim()}>
              <Search />
              Search
            </button>
          </form>
          <div className="row">
            {works && works.works.length > 0 && (
              <select
                aria-label="Matching work"
                value={work}
                disabled={active}
                onChange={(e) => {
                  setWork(e.target.value);
                  setPage(1);
                }}
              >
                {works.works.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.title} · {w.author}{" "}
                    {w.count
                      ? "(" + w.count + " editions across all languages)"
                      : ""}
                  </option>
                ))}
              </select>
            )}
            {workPage > 1 && (
              <button disabled={active} onClick={() => search(workPage - 1)}>
                Previous works
              </button>
            )}
            {works?.more && (
              <button disabled={active} onClick={() => search(workPage + 1)}>
                More works
              </button>
            )}
          </div>
          {loading && <p role="status">{loading}</p>}
          {error && <p className="warning">{error}</p>}
          {options?.editions.map((e) => (
            <div className="line" key={e.id}>
              <div>
                <b>{e.title}</b> · {e.date || "Undated"}
                <small>
                  {[e.publisher, e.format, e.language]
                    .filter(Boolean)
                    .join(" · ")}
                </small>
                <small>
                  {e.isbn ? "ISBN " + e.isbn : "No ISBN"} · {e.id}
                </small>
              </div>
              <div className="row">
                {e.isbn && (
                  <button disabled={active} onClick={() => select(e.id, true)}>
                    Use ISBN only
                  </button>
                )}
                <button disabled={active} onClick={() => select(e.id)}>
                  Use all metadata
                </button>
              </div>
            </div>
          ))}
          {options && !options.editions.length && (
            <p>
              No English editions found on this page.
              {options.more && " Try More editions."}
            </p>
          )}
          <div className="row">
            {page > 1 && (
              <button disabled={active} onClick={() => setPage(page - 1)}>
                Previous editions
              </button>
            )}
            {options?.more && (
              <button disabled={active} onClick={() => setPage(page + 1)}>
                More editions
              </button>
            )}
          </div>
        </>
      )}
    </div>
  );
}
