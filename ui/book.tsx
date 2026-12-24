import React, { useState } from "react";
import {
  BookOpen,
  ChevronLeft,
  ChevronRight,
  Download,
  History,
  Search,
  Check,
} from "lucide-react";
import { api, Cover, Modal, notify, useData, when } from "./common";

import {
  names,
  lookupMetadata,
  type Detail,
  type Match,
  type Fields,
} from "./metadata";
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
  id,
  close,
  refresh,
}: {
  id: string;
  close: () => void;
  refresh: () => void;
}) {
  const b = useData<Detail>("books/" + id);
  return b ? <Editor b={b} close={close} refresh={refresh} /> : null;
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
  const [code, lookup] = useState(b.isbn),
    [candidate, show] = useState<Match>(),
    [selected, pick] = useState<string[]>([]),
    [busy, wait] = useState(""),
    [reading, read] = useState(false);
  const source = (k: string) => b.history.find((h) => h.field === k)?.source;
  async function find() {
    wait("Looking up…");
    show(undefined);
    pick([]);
    try {
      const m = await lookupMetadata(code);
      show(m);
      pick([...Object.keys(m.fields), ...(m.cover ? ["cover"] : [])]);
    } catch (e) {
      notify(String(e));
    } finally {
      wait("");
    }
  }
  async function save(e: React.FormEvent) {
    e.preventDefault();
    wait("Saving…");
    const updated = { ...fields };
    if (candidate)
      for (const k of names)
        if (selected.includes(k)) updated[k] = candidate.fields[k] || fields[k];
    try {
      await api(
        "books/" + b.id,
        {
          fields: updated,
          hash: b.hash,
          code: candidate ? code.trim() : "",
          selected,
        },
        "PATCH",
      );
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
  function option(k: string, value: React.ReactNode) {
    return (
      <label className="choice">
        <input
          type="checkbox"
          checked={selected.includes(k)}
          onChange={() =>
            pick(
              selected.includes(k)
                ? selected.filter((v) => v !== k)
                : [...selected, k],
            )
          }
        />
        {value}
        {source(k) === "Manual" && <small>Replaces manual edit</small>}
      </label>
    );
  }
  return (
    <Modal close={close}>
      <div className="bookhead">
        <Cover b={b} />
        <div>
          <small>EPUB · {b.chapters} chapters</small>
          <h2>{b.title}</h2>
          <p>{b.author}</p>
          <div className="row">
            {!b.invalid && (
              <button className="primary" onClick={() => read(true)}>
                <BookOpen />
                Read book
              </button>
            )}
            <a className="btn" href={"/api/books/" + b.id + "/file"}>
              <Download />
              EPUB
            </a>
          </div>
        </div>
      </div>
      {b.invalid ? (
        <p className="warning">{b.invalid}</p>
      ) : (
        <form onSubmit={save}>
          <div className="lookup">
            <b>Open Library</b>
            <input
              aria-label="Lookup ISBN"
              value={code}
              disabled={!!busy}
              placeholder="ISBN-10 or ISBN-13"
              onChange={(e) => {
                lookup(e.target.value);
                show(undefined);
                pick([]);
              }}
            />
            <button type="button" disabled={!code || !!busy} onClick={find}>
              <Search />
              {busy || "Look up"}
            </button>
          </div>
          {candidate && (
            <>
              <p>Uncheck any suggestions you want to skip before saving.</p>
              {candidate.cover &&
                option(
                  "cover",
                  <>
                    <img
                      width="56"
                      src={
                        "/api/lookup/" +
                        encodeURIComponent(code.trim()) +
                        "/cover"
                      }
                    />
                    Use this cover
                  </>,
                )}
            </>
          )}
          <div className="fields">
            {names.map((k) => (
              <div key={k} className={k === "description" ? "full" : ""}>
                <label>
                  {k === "isbn" ? "ISBN" : k} <small>{source(k)}</small>
                  {React.createElement(
                    k === "description" ? "textarea" : "input",
                    {
                      value: fields[k],
                      disabled: selected.includes(k),
                      onChange: (e: React.ChangeEvent<HTMLInputElement>) =>
                        set({ ...fields, [k]: e.target.value }),
                    },
                  )}
                </label>
                {candidate?.fields[k] && option(k, candidate.fields[k])}
              </div>
            ))}
          </div>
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
            <button disabled={!!busy} className="primary">
              <Check />
              Save changes
            </button>
          </footer>
        </form>
      )}
    </Modal>
  );
}
