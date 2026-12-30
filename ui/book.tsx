import { EditionPicker } from "./editions";
import React, { useState } from "react";
import {
  BookOpen,
  ChevronLeft,
  ChevronRight,
  Download,
  History,
  Search,
  Check,
  Trash2,
} from "lucide-react";
import {
  api,
  Cover,
  StarButton,
  diskSize,
  Loading,
  Modal,
  notify,
  useData,
  when,
} from "./common";

import { names, lookupMetadata, type Detail, type Fields } from "./metadata";
import {
  apply,
  CoverNotice,
  EditFields,
  proposal,
  editionProposal,
  type Proposal,
} from "./comparison";

function PageCount({ id }: { id: string }) {
  const count = useData<{ pages: number; estimated: boolean }>(
    "books/" + id + "/pages",
  );
  if (!count) return null;
  return (
    <span
      title={
        count.estimated ? "Estimated at 250 words per page" : "EPUB pagination"
      }
    >
      {" "}
      · {count.estimated ? "≈ " : ""}
      {count.pages} {count.pages === 1 ? "page" : "pages"}
    </span>
  );
}
function Reader({ b, close }: { b: Detail; close: () => void }) {
  const [idx, set] = useState(0);
  const [size, font] = useState(20);
  const data = useData<{ html: string }>("books/" + b.id + "/chapter/" + idx);
  return (
    <Modal close={close} wide>
      <header>
        <BookOpen />
        {b.title}
      </header>
      {!data && <Loading failed={data === null}>Loading chapter…</Loading>}
      <iframe
        title="Book chapter"
        sandbox=""
        referrerPolicy="no-referrer"
        srcDoc={`<!doctype html><meta charset=utf-8><meta http-equiv="Content-Security-Policy" content="default-src 'none';img-src data:;style-src 'unsafe-inline'"><style>body{margin:3em auto;max-width:36em;padding:0 6%;font:${size}px/1.65 Georgia,serif;overflow-wrap:anywhere;color:#26342f}img{max-width:100%;max-height:75vh;display:block;margin:auto}pre{white-space:pre-wrap}</style>${data?.html || ""}`}
      />
      <footer>
        <button disabled={!idx} onClick={() => set(idx - 1)}>
          <ChevronLeft />
          Previous
        </button>
        <select
          aria-label="Chapter"
          value={idx}
          onChange={(e) => set(+e.target.value)}
        >
          {Array.from({ length: b.chapters }, (_, i) => (
            <option key={i} value={i}>
              Chapter {i + 1} of {b.chapters}
            </option>
          ))}
        </select>
        <button
          className="icon"
          disabled={size < 15}
          onClick={() => font(size - 2)}
        >
          A−
        </button>
        <button
          className="icon"
          disabled={size > 32}
          onClick={() => font(size + 2)}
        >
          A+
        </button>
        <button disabled={idx + 1 >= b.chapters} onClick={() => set(idx + 1)}>
          Next
          <ChevronRight />
        </button>
      </footer>
    </Modal>
  );
}
export function BookModal({
  deleteOnly,
  id,
  close,
  refresh,
}: {
  deleteOnly?: boolean;
  id: string;
  close: () => void;
  refresh: () => void;
}) {
  const b = useData<Detail>("books/" + id);
  if (b && deleteOnly)
    return (
      <DeleteDialog b={b} cancel={close} close={close} refresh={refresh} />
    );
  return b ? (
    <Editor b={b} close={close} refresh={refresh} />
  ) : (
    <Modal close={close}>
      <Loading failed={b === null}>Opening book…</Loading>
    </Modal>
  );
}
function Editor({
  b,
  close,
  refresh,
}: {
  b: Detail;
  close: () => void;
  refresh: () => void;
}) {
  const [fields, set] = useState<Fields>(
    Object.fromEntries(names.map((k) => [k, b[k]])) as Fields,
  );
  const [hasRead, setRead] = useState(!!b.has_read);
  async function toggleRead() {
    wait("Updating…");
    try {
      await api("reading-status", { ids: [b.id], read: !hasRead });
      setRead(!hasRead);
      refresh();
      notify(hasRead ? "Marked as unread" : "Marked as read");
    } catch (e) {
      notify(String(e));
    } finally {
      wait("");
    }
  }
  const [code, lookup] = useState(b.isbn),
    [candidate, show] = useState<Proposal>(),
    [confirming, confirm] = useState(false),
    [busy, wait] = useState(""),
    [reading, read] = useState(false);
  const source = (k: string) => b.history.find((h) => h.field === k)?.source;
  const edits = {
    ...Object.fromEntries(
      names.filter((k) => fields[k] !== b[k]).map((k) => [k, fields[k]]),
    ),
    ...candidate?.edits,
  };
  async function find() {
    wait("Looking up…");

    try {
      const m = await lookupMetadata(code);
      show(proposal(b, code.trim(), m, edits));
    } catch (e) {
      notify(String(e));
    } finally {
      wait("");
    }
  }
  async function save(e: React.FormEvent) {
    e.preventDefault();
    wait("Saving…");
    try {
      if (candidate) await apply(candidate);
      else await api("books/" + b.id, { fields, hash: b.hash }, "PATCH");
      refresh();
      close();
      notify("Metadata saved to EPUB");
    } catch (e) {
      notify(String(e));
    } finally {
      wait("");
    }
  }
  if (reading) return <Reader b={b} close={() => read(false)} />;
  if (confirming)
    return (
      <DeleteDialog
        b={b}
        cancel={() => confirm(false)}
        close={close}
        refresh={refresh}
      />
    );
  return (
    <Modal close={close} wide={!!candidate} busy={busy === "Saving…"}>
      <div className="bookhead">
        <Cover b={b} />
        <div>
          <small>
            EPUB · {b.chapters} {b.chapters === 1 ? "chapter" : "chapters"}
            {!b.invalid && <PageCount id={b.id} />}
            {b.file_size != null && (
              <span title="EPUB file size"> · {diskSize(b.file_size)}</span>
            )}
          </small>
          <h2>{b.title}</h2>
          <p>{b.author}</p>
          <div className="row">
            {!b.invalid && (
              <button className="primary" onClick={() => read(true)}>
                <BookOpen />
                Read book
              </button>
            )}
            <StarButton book={b} refresh={refresh} detail disabled={!!busy} />
            <button disabled={!!busy} onClick={toggleRead}>
              {hasRead && <Check />}
              {busy === "Updating…"
                ? busy
                : hasRead
                  ? "Mark as unread"
                  : "Mark as read"}
            </button>
            <a
              className="btn"
              href={"/api/books/" + b.id + "/file"}
              onClick={() => notify("Starting EPUB download…")}
            >
              <Download />
              EPUB
            </a>
            <button
              disabled={!!busy}
              className="delete-book"
              onClick={() => confirm(true)}
            >
              <Trash2 />
              Delete book
            </button>
          </div>
        </div>
      </div>
      {b.invalid ? (
        <p className="warning">{b.invalid}</p>
      ) : (
        <>
          <div className="lookup">
            <b>Open Library</b>
            <input
              aria-label="Lookup ISBN"
              value={code}
              disabled={!!busy}
              placeholder="ISBN-10 or ISBN-13"
              onChange={(e) => {
                lookup(e.target.value);
                if (candidate) set({ ...fields, ...candidate.edits });
                show(undefined);
              }}
            />
            <button type="button" disabled={!code || !!busy} onClick={find}>
              <Search />
              {busy === "Looking up…" ? busy : "Look up"}
            </button>
          </div>
          <EditionPicker
            book={{ ...b, ...edits }}
            disabled={!!busy}
            selected={
              candidate?.source.startsWith("OL") ? candidate.source : undefined
            }
            choose={(id, match) => {
              if (match.fields.isbn) lookup(match.fields.isbn);
              show(editionProposal(b, id, match, edits));
            }}
          />
          {!candidate && b.suggested_title && fields.title === b.title && (
            <div className="title-suggestion">
              <div>
                <small>Suggested title</small>
                <br />
                <b>{b.suggested_title}</b>
              </div>
              <button
                disabled={!!busy}
                onClick={() => set({ ...fields, title: b.suggested_title! })}
              >
                Use title case
              </button>
            </div>
          )}
          <form onSubmit={save}>
            {candidate ? (
              <>
                <p>
                  Compare &amp; edit fields. Only checked changes will be saved.
                </p>
                <CoverNotice p={candidate} />
                <EditFields p={candidate} disabled={!!busy} change={show} />
              </>
            ) : (
              <div className="fields">
                {names.map((k) => (
                  <div
                    key={k}
                    className={
                      k === "description" || k === "genres" ? "full" : ""
                    }
                  >
                    <label>
                      {k === "isbn" ? "ISBN" : k} <small>{source(k)}</small>
                      {React.createElement(
                        k === "description" ? "textarea" : "input",
                        {
                          placeholder:
                            k === "genres"
                              ? "Separate genres with semicolons"
                              : undefined,
                          value: fields[k],
                          disabled: !!busy,
                          onChange: (e: React.ChangeEvent<HTMLInputElement>) =>
                            set({ ...fields, [k]: e.target.value }),
                        },
                      )}
                    </label>
                  </div>
                ))}
              </div>
            )}
            <details>
              <summary>
                <History /> Metadata history
              </summary>
              {b.history.map((h, i) => (
                <p key={i}>
                  <b>{h.field}</b> ·{" "}
                  {h.url ? (
                    <a target="_blank" rel="noreferrer" href={h.url}>
                      {h.source}
                    </a>
                  ) : (
                    h.source
                  )}{" "}
                  · {when(h.stamp)}
                  <br />
                  {h.previous && h.previous + " → "}
                  {h.value || "Cleared"}
                </p>
              ))}
            </details>
            <footer>
              <small>{b.path}</small>
              <button
                disabled={!!busy || candidate?.selected.length === 0}
                className="primary"
              >
                <Check />
                {busy === "Saving…" ? busy : "Save changes"}
              </button>
            </footer>
          </form>
        </>
      )}
    </Modal>
  );
}

function DeleteDialog({
  b,
  cancel,
  close,
  refresh,
}: {
  b: Detail;
  cancel: () => void;
  close: () => void;
  refresh: () => void;
}) {
  const [busy, wait] = useState("");
  async function remove() {
    wait("Deleting…");
    try {
      await api("books/" + b.id, { hash: b.hash }, "DELETE");
      refresh();
      close();
      notify("Book deleted from library");
    } catch (e) {
      notify(String(e));
    } finally {
      wait("");
    }
  }
  return (
    <Modal busy={!!busy} close={cancel}>
      <h2>Delete book?</h2>
      <p>
        <strong>{b.title}</strong> by {b.author}
      </p>
      <p className="delete-path">{b.path}</p>
      <p>
        This permanently deletes the EPUB and metadata history from BookSync.
        Copies on your reader stay in place.
      </p>
      <footer>
        <button disabled={!!busy} onClick={cancel}>
          Cancel
        </button>
        <button className="danger" disabled={!!busy} onClick={remove}>
          <Trash2 />
          {busy || "Delete permanently"}
        </button>
      </footer>
    </Modal>
  );
}
