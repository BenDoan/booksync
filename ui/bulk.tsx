import { useRef, useState } from "react";
import { Check, ChevronRight, Search } from "lucide-react";
import { api, labels, Library, Modal, notify, useData, Volume } from "./common";
import { EditionPicker } from "./editions";
import {
  Detail,
  lookupMetadata,
  Match,
  names,
  Fields,
  searchWorks,
  WorkResults,
} from "./metadata";

type Selection = { book: Volume; code: string };
type Field = (typeof names)[number] | "cover";
type Proposal = {
  current: Detail;
  match: Match;
  source: string;
  edits: Partial<Fields>;
  changes: Field[];
  selected: Field[];
};
type Row = Selection & {
  proposal?: Proposal;
  works?: WorkResults;
  error?: string;
  saved?: boolean;
};
const fieldNames: Field[] = [...names, "cover"];
const label = (k: Field) =>
  k === "isbn" ? "ISBN" : k[0].toUpperCase() + k.slice(1);

function proposal(
  current: Detail,
  source = "",
  match: Match = { fields: {}, url: "", cover: "" },
  edits: Partial<Fields> = {},
): Proposal {
  const values = { ...match.fields, ...edits };
  const changes = fieldNames.filter((k) =>
    k === "cover"
      ? !!match.cover
      : values[k] !== undefined && values[k] !== current[k],
  );
  return { current, source, match, edits, changes, selected: changes };
}

function editField(p: Proposal, key: keyof Fields, value: string): Proposal {
  const edits = { ...p.edits, [key]: value };
  const next = proposal(p.current, p.source, p.match, edits);
  next.selected = next.changes.filter(
    (k) => k === key || p.selected.includes(k),
  );
  return next;
}

async function apply({ proposal: p }: Row) {
  if (!p) return;
  const { current, match, edits, selected, source } = p;
  const values = { ...match.fields, ...edits };
  const fields = Object.fromEntries(
    names.filter((k) => selected.includes(k)).map((k) => [k, values[k]]),
  );
  const fromLookup = selected.filter(
    (k) => k === "cover" || edits[k] === undefined,
  );
  await api(
    "books/" + current.id,
    {
      fields,
      code: fromLookup.length ? source : "",
      selected: fromLookup,
      hash: current.hash,
    },
    "PATCH",
  );
}

function Editor({
  expanded,
  ...props
}: Parameters<typeof EditFields>[0] & { expanded: boolean }) {
  const [open, setOpen] = useState(expanded);
  return (
    <details open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Compare & edit fields</summary>
      {open && <EditFields {...props} />}
    </details>
  );
}

function EditFields({
  p,
  disabled,
  change,
}: {
  p: Proposal;
  disabled: boolean;
  change: (p: Proposal) => void;
}) {
  const fields: Field[] = [...names];
  if (p.match.cover) fields.push("cover");
  return (
    <div>
      {fields.map((k) => {
        const value =
          k === "cover"
            ? ""
            : (p.edits[k] ?? p.match.fields[k] ?? p.current[k]);
        const props =
          k === "cover"
            ? null
            : {
                "aria-label": label(k) + " for " + p.current.title,
                disabled,
                value,
                onChange: (
                  e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>,
                ) => change(editField(p, k, e.target.value)),
              };
        return (
          <div className="comparison" key={k}>
            <label>
              <input
                type="checkbox"
                disabled={disabled || !p.changes.includes(k)}
                checked={p.selected.includes(k)}
                onChange={(e) =>
                  change({
                    ...p,
                    selected: e.target.checked
                      ? [...p.selected, k]
                      : p.selected.filter((x) => x !== k),
                  })
                }
              />
              {label(k)}
              {p.current.history.find((h) => h.field === k)?.source ===
                "Manual" && <small className="warning">Manual edit</small>}
            </label>
            <span>
              {k === "cover" ? (
                p.current.cover ? (
                  <img
                    alt="Current"
                    loading="lazy"
                    src={"/api/cover/" + p.current.cover}
                  />
                ) : (
                  "No cover"
                )
              ) : (
                p.current[k] || "Empty"
              )}
            </span>
            <ChevronRight />
            {k === "cover" ? (
              <img
                alt="Suggested"
                loading="lazy"
                src={"/api/lookup/" + encodeURIComponent(p.source) + "/cover"}
              />
            ) : k === "description" ? (
              <textarea {...props} />
            ) : (
              <input {...props} />
            )}
          </div>
        );
      })}
    </div>
  );
}

export function BulkUpdate({
  initialScope,
  initialQuery,
  close,
  refresh,
}: {
  initialScope: string;
  initialQuery: string;
  close: () => void;
  refresh: () => void;
}) {
  const [scope, setScope] = useState(initialScope),
    [query, search] = useState(initialQuery),
    [page, setPage] = useState(0);
  const [choices, choose] = useState<Map<string, Selection>>(new Map());
  const [rows, setRows] = useState<Row[]>([]);
  const [step, setStep] = useState<"select" | "review" | "results">("select");
  const [progress, report] = useState("");
  const controller = useRef<AbortController | null>(null);
  const [revision, reload] = useState(0);
  const [selecting, setSelecting] = useState(false);
  const pageUrl = (index: number) =>
    "books?" + new URLSearchParams({ q: query, scope, page: String(index) });
  const library = useData<Library>(pageUrl(page), revision);
  const books = library?.books.filter((b) => !b.invalid) ?? [];
  const eligible = books.filter((b) => b.isbn_ok);
  const selectedPage =
    eligible.length > 0 && eligible.every((b) => choices.has(b.id));
  const pending = rows.filter((r) => !r.saved && r.proposal?.selected.length);
  const errors = rows.filter((r) => r.error);
  const saved = rows.filter((r) => r.saved);
  const busy = !!progress;
  const body = useRef<HTMLDivElement>(null);
  function jump() {
    body.current?.scrollTo(0, 0);
  }
  function update(id: string, patch: Partial<Row>) {
    setRows((prev) =>
      prev.map((r) => (r.book.id === id ? { ...r, ...patch } : r)),
    );
  }
  function changeSelection(book: Volume, code?: string) {
    const next = new Map(choices);
    if (code === undefined) next.delete(book.id);
    else next.set(book.id, { book, code });
    choose(next);
  }
  async function selectAll() {
    setSelecting(true);
    const next = new Map(choices);
    try {
      for (let index = 0; ; index++) {
        const result = await api<Library>(pageUrl(index));
        for (const book of result.books) {
          if (!book.invalid && !next.has(book.id))
            next.set(book.id, { book, code: book.isbn });
        }
        if (!result.books.length || (index + 1) * 48 >= result.total) break;
      }
      choose(next);
    } catch (e) {
      notify("Selection unchanged. " + String(e));
    } finally {
      setSelecting(false);
    }
  }
  function selectPage() {
    const next = new Map(choices);
    for (const book of eligible) {
      if (selectedPage) next.delete(book.id);
      else if (!next.has(book.id)) next.set(book.id, { book, code: book.isbn });
    }
    choose(next);
  }
  async function run(mode: "lookup" | "edit" | "save", items: Row[]) {
    if (controller.current) return;
    const ctl = new AbortController();
    controller.current = ctl;
    jump();
    if (mode !== "save") {
      setRows(items);
      setStep("review");
    }
    try {
      for (const [i, item] of items.entries()) {
        if (ctl.signal.aborted) break;
        report(
          (mode === "lookup"
            ? "Looking up"
            : mode === "edit"
              ? "Opening"
              : "Saving") +
            " " +
            (i + 1) +
            " of " +
            items.length +
            " · " +
            item.book.title,
        );
        try {
          if (mode !== "save") {
            const current = await api<Detail>("books/" + item.book.id);
            update(item.book.id, { proposal: proposal(current) });
            if (mode === "edit") {
              if (item.code.trim() && item.code.trim() !== current.isbn)
                update(current.id, {
                  proposal: editField(
                    proposal(current),
                    "isbn",
                    item.code.trim(),
                  ),
                });
              continue;
            }
            const code = item.code.trim();
            if (!code || (!current.isbn_ok && code === current.isbn)) {
              const works = await searchWorks(
                current.title,
                current.author,
                1,
                ctl.signal,
              );
              update(current.id, { works });
            } else {
              const match = await lookupMetadata(code, ctl.signal);
              update(current.id, { proposal: proposal(current, code, match) });
            }
          } else {
            await apply(item);
            update(item.book.id, { saved: true, error: undefined });
          }
        } catch (e) {
          if (!ctl.signal.aborted || mode === "save")
            update(item.book.id, {
              error: e instanceof Error ? e.message : String(e),
            });
        }
      }
    } finally {
      if (mode === "save") {
        reload((v) => v + 1);
        refresh();
        setStep("results");
      }
      report("");
      controller.current = null;
      jump();
    }
  }
  function toggleAll(field: Field | undefined, checked: boolean) {
    setRows((prev) =>
      prev.map((row) => {
        const p = row.proposal;
        if (!p) return row;
        const selected = p.changes.filter((k) =>
          !field || k === field ? checked : p.selected.includes(k),
        );
        return { ...row, proposal: { ...p, selected } };
      }),
    );
  }

  return (
    <Modal wide busy={busy} close={close}>
      <div className="bulk">
        <h2>Bulk metadata update</h2>
        <small>
          Open Library ·{" "}
          {step === "select"
            ? "Choose books"
            : step === "review"
              ? "Review changes"
              : "Results"}
        </small>
        {step === "select" ? (
          <>
            <p>
              Books without an ISBN use title and author search. Choose an
              edition during review or edit the books yourself.
            </p>
            <div className="row bulk-tools">
              <input
                type="search"
                disabled={selecting}
                placeholder="Find books"
                aria-label="Find books"
                value={query}
                onChange={(e) => {
                  search(e.target.value);
                  setPage(0);
                  jump();
                }}
              />
              <select
                aria-label="Health filter"
                disabled={selecting}
                value={scope}
                onChange={(e) => {
                  setScope(e.target.value);
                  setPage(0);
                  jump();
                }}
              >
                <option value="">All books</option>
                {Object.entries(labels)
                  .filter(([k]) => k !== "invalid")
                  .map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
              </select>
              <button
                onClick={selectAll}
                disabled={selecting || !library?.total}
                title="Select all readable books matching these filters across every page"
              >
                {selecting ? "Selecting…" : "Select all"}
              </button>
              <button
                onClick={selectPage}
                disabled={selecting || !eligible.length}
              >
                {selectedPage ? "Deselect" : "Select"} ISBNs on page
              </button>
            </div>
            <div ref={body} className="bulk-body" inert={selecting}>
              {books.map((book) => {
                const item = choices.get(book.id);
                return (
                  <div className="batch-book" key={book.id}>
                    <label>
                      <input
                        type="checkbox"
                        checked={!!item}
                        onChange={(e) =>
                          changeSelection(
                            book,
                            e.target.checked ? book.isbn : undefined,
                          )
                        }
                      />
                      <span>
                        <b>{book.title}</b>
                        <small>{book.author}</small>
                      </span>
                    </label>
                    <input
                      aria-label={"ISBN for " + book.title}
                      placeholder="Search by title & author"
                      value={item?.code ?? book.isbn}
                      onChange={(e) => changeSelection(book, e.target.value)}
                    />
                  </div>
                );
              })}
              {library && !books.length && (
                <p>No readable books on this page.</p>
              )}
            </div>
            <footer inert={selecting}>
              <div className="row">
                {choices.size} selected
                {choices.size > 0 && (
                  <button onClick={() => choose(new Map())}>Clear</button>
                )}
              </div>
              {library && library.total > 48 && (
                <div className="row">
                  <button
                    disabled={!page}
                    onClick={() => {
                      setPage(page - 1);
                      jump();
                    }}
                  >
                    Previous
                  </button>
                  {page + 1} / {Math.ceil(library.total / 48)}
                  <button
                    disabled={(page + 1) * 48 >= library.total}
                    onClick={() => {
                      setPage(page + 1);
                      jump();
                    }}
                  >
                    Next
                  </button>
                </div>
              )}
              <div className="row">
                <button
                  disabled={!choices.size}
                  onClick={() => run("edit", [...choices.values()])}
                >
                  Edit selected
                </button>
                <button
                  disabled={!choices.size}
                  className="primary"
                  onClick={() =>
                    run(
                      "lookup",
                      [...choices.values()].map((v) => ({
                        ...v,
                        code: v.code.trim(),
                      })),
                    )
                  }
                >
                  <Search />
                  Look up selected
                </button>
              </div>
            </footer>
          </>
        ) : (
          <>
            {busy ? (
              <p role="status">{progress} · Keep this tab open.</p>
            ) : step === "review" ? (
              <p role="status">
                {errors.length > 0 && <strong>{errors.length} failed. </strong>}
                Choose editions or edit fields below. Checked values replace
                existing metadata, including manual edits.
              </p>
            ) : (
              <p role="status">
                {saved.length} saved · {errors.length} failed ·{" "}
                {rows.length - saved.length - errors.length} skipped
              </p>
            )}
            {step === "review" && !busy && (
              <div className="row bulk-tools">
                <button onClick={() => toggleAll(undefined, true)}>
                  Select all
                </button>
                <button onClick={() => toggleAll(undefined, false)}>
                  Clear all
                </button>
                {fieldNames.map((k) => {
                  const affected = rows.filter((r) =>
                    r.proposal?.changes.includes(k),
                  );
                  if (!affected.length) return null;
                  const n = affected.filter((r) =>
                    r.proposal?.selected.includes(k),
                  ).length;
                  return (
                    <label key={k}>
                      <input
                        type="checkbox"
                        checked={n === affected.length}
                        ref={(el) => {
                          if (el)
                            el.indeterminate = n > 0 && n < affected.length;
                        }}
                        onChange={(e) => toggleAll(k, e.target.checked)}
                      />
                      {label(k)}
                    </label>
                  );
                })}
              </div>
            )}
            <div ref={body} className="bulk-body">
              {rows.map(({ book, proposal: p, works, code, error, saved }) => (
                <div key={book.id} className="batch-review">
                  <div className="batch-book">
                    <label>
                      {step === "review" && !!p?.changes.length && (
                        <input
                          type="checkbox"
                          aria-label={"Include " + book.title}
                          disabled={busy}
                          checked={!!p.selected.length}
                          onChange={(e) =>
                            update(book.id, {
                              proposal: {
                                ...p,
                                selected: e.target.checked ? p.changes : [],
                              },
                            })
                          }
                        />
                      )}
                      <span>
                        <b>
                          {saved && p?.selected.includes("title")
                            ? (p.edits.title ?? p.match.fields.title)
                            : book.title}
                        </b>
                        <small>
                          {saved && p?.selected.includes("author")
                            ? (p.edits.author ?? p.match.fields.author)
                            : book.author}{" "}
                          {(p?.edits.isbn ?? p?.match.fields.isbn ?? code) &&
                            " · " +
                              (p?.edits.isbn ?? p?.match.fields.isbn ?? code)}
                        </small>
                      </span>
                    </label>
                    <small>
                      {saved
                        ? "Saved"
                        : error
                          ? "Failed"
                          : !p
                            ? busy
                              ? "Waiting"
                              : "Skipped"
                            : !p.changes.length
                              ? step === "review" && works && !p.source
                                ? "Choose an edition"
                                : "No changes"
                              : step === "results"
                                ? "Skipped"
                                : p.selected.length +
                                  " of " +
                                  p.changes.length +
                                  " selected"}
                    </small>
                  </div>
                  {error && <div className="warning">{error}</div>}
                  {step === "review" && p && (
                    <>
                      {!busy &&
                        (works ||
                          error ||
                          !p.source ||
                          p.source.startsWith("OL")) && (
                          <EditionPicker
                            book={p.current}
                            results={works}
                            selected={
                              p.source.startsWith("OL") ? p.source : undefined
                            }
                            disabled={busy}
                            choose={(id, match) =>
                              update(book.id, {
                                proposal: proposal(
                                  p.current,
                                  id,
                                  match,
                                  p.edits,
                                ),
                                error: undefined,
                              })
                            }
                          />
                        )}
                      <Editor
                        key={p.source}
                        expanded={rows.length <= 3 || p.source.startsWith("OL")}
                        p={p}
                        disabled={busy}
                        change={(next) =>
                          update(book.id, {
                            proposal: next,
                            error: undefined,
                          })
                        }
                      />
                    </>
                  )}
                </div>
              ))}
            </div>
            <footer>
              {busy ? (
                <button onClick={() => controller.current?.abort()}>
                  Stop after current request
                </button>
              ) : (
                <>
                  <button
                    onClick={() => {
                      setStep("select");
                      setRows([]);
                      jump();
                      if (step === "results") {
                        setPage(0);
                        if (errors.length) {
                          setScope("");
                          search("");
                        }
                        choose(
                          new Map(
                            errors.map((r) => [
                              r.book.id,
                              { book: r.book, code: r.code },
                            ]),
                          ),
                        );
                      }
                    }}
                  >
                    {step === "results"
                      ? errors.length
                        ? "Review failed books"
                        : "Choose more books"
                      : "Back to selection"}
                  </button>
                  {step === "review" ? (
                    <button
                      disabled={!pending.length}
                      className="primary"
                      onClick={() => run("save", pending)}
                    >
                      <Check />
                      Update {pending.length}{" "}
                      {pending.length === 1 ? "book" : "books"}
                    </button>
                  ) : (
                    <button className="primary" onClick={close}>
                      Done
                    </button>
                  )}
                </>
              )}
            </footer>
          </>
        )}
      </div>
    </Modal>
  );
}
