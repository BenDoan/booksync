import { useState } from "react";
import { api, useData, Modal, notify, Loading } from "./common";

type Job = {
  run: string;
  total: number;
  pending?: number;
  ready?: number;
  cancelled?: number;
  skipped?: number;
  failed?: number;
};
type Item = {
  id: string;
  title: string;
  author: string;
  raw: string;
  url: string;
  suggestion: string;
  reason: string;
};
type Results = Job & { items: Item[]; page_size: number };

export function GenreFetch({
  missing,
  refresh,
}: {
  missing: number;
  refresh: () => void;
}) {
  const [version, reload] = useState(0);
  const [review, show] = useState(false);
  const [busy, wait] = useState("");
  const job = useData<Job>("genre-fetch", version, 2000, true);
  const pending = job?.pending || 0;
  const ready = job?.ready || 0;
  const skipped = (job?.skipped || 0) + (job?.failed || 0);
  async function command(action: "start" | "cancel") {
    wait(action === "start" ? "Starting…" : "Stopping…");
    try {
      await api("genre-fetch", { action, run: job?.run });
      reload((v) => v + 1);
    } catch (e) {
      notify(String(e));
    } finally {
      wait("");
    }
  }
  return (
    <section className="panel genre-fetch" aria-label="Genre lookup">
      <div className="between">
        <strong>Genre lookup</strong>
        <div className="row">
          {!pending && !!(ready + skipped) && (
            <button onClick={() => show(true)}>Review results</button>
          )}
          {!!pending ? (
            <button disabled={!!busy} onClick={() => command("cancel")}>
              {busy || "Cancel lookup"}
            </button>
          ) : (
            !ready && (
              <button
                className="primary"
                disabled={!job || !missing || !!busy}
                onClick={() => command("start")}
              >
                {busy || "Fetch missing genres"}
              </button>
            )
          )}
        </div>
      </div>
      {!!pending && job && (
        <>
          <progress
            aria-label="Genre lookup progress"
            max={job.total}
            value={job.total - pending}
          />
          <p role="status">
            {job.total - pending} of {job.total} checked · {ready} suggestions ·
            You can close this tab.
          </p>
        </>
      )}
      {!pending && !!job?.total && (
        <p role="status">
          {job.cancelled ? "Lookup stopped" : "Lookup complete"} · {ready} to
          review · {job.skipped || 0} without a match · {job.failed || 0} failed
        </p>
      )}
      <small>
        Check books without genres against Open Library. Existing genres stay
        unchanged. Review suggestions before saving.
      </small>
      {review && (
        <Review
          close={() => {
            show(false);
            reload((v) => v + 1);
            refresh();
          }}
        />
      )}
    </section>
  );
}

function Review({ close }: { close: () => void }) {
  const [page, setPage] = useState(0);
  const [version, reload] = useState(0);
  const [busy, wait] = useState("");
  const [error, fail] = useState("");
  const data = useData<Results>("genre-fetch?page=" + page, version);
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const suggestions = data?.items.filter((i) => i.suggestion) || [];
  const selected = suggestions.filter((i) => !excluded.has(i.id));
  const total = (data?.ready || 0) + (data?.skipped || 0) + (data?.failed || 0);
  function toggle(items: Item[], checked: boolean) {
    const next = new Set(excluded);
    for (const item of items)
      if (checked) next.delete(item.id);
      else next.add(item.id);
    setExcluded(next);
  }
  async function apply(action: "save" | "dismiss") {
    if (!data) return;
    fail("");
    let done = 0;
    try {
      for (const item of selected) {
        wait(
          (action === "save" ? "Saving" : "Dismissing") +
            " " +
            (done + 1) +
            " of " +
            selected.length +
            "…",
        );
        await api("genre-fetch", {
          action,
          run: data.run,
          id: item.id,
          genres: edits[item.id] ?? item.suggestion,
        });
        done++;
      }
      notify(done + (action === "save" ? " saved" : " dismissed"));
    } catch (e) {
      fail(String(e));
    } finally {
      if (done === total) close();
      else {
        setPage(
          Math.min(
            page,
            Math.max(0, Math.ceil((total - done) / data.page_size) - 1),
          ),
        );
        reload((v) => v + 1);
      }
      wait("");
    }
  }
  return (
    <Modal wide close={close} busy={!!busy}>
      <h2>Review genres</h2>
      <p>
        Only checked books on this page will change. Separate genres with
        semicolons. Dismiss suggestions to leave those books unchanged.
      </p>
      {error && (
        <p className="warning" role="alert">
          {error}
        </p>
      )}
      {!data ? (
        <Loading failed={data === null}>Loading results…</Loading>
      ) : (
        <>
          {!!suggestions.length && (
            <label className="choice">
              <input
                disabled={!!busy}
                type="checkbox"
                checked={selected.length === suggestions.length}
                onChange={(e) => toggle(suggestions, e.target.checked)}
              />
              Select page
            </label>
          )}
          {data.items.map((item) => (
            <div className="genre-result" key={item.id}>
              <div>
                <b>{item.title}</b>
                <small>{item.author}</small>
                {item.url && (
                  <a target="_blank" rel="noreferrer" href={item.url}>
                    Open Library{" "}
                    {item.url.includes("/works/") ? "work" : "edition"}
                  </a>
                )}
                {item.raw && (
                  <details>
                    <summary>Original subjects</summary>
                    {item.raw}
                  </details>
                )}
              </div>
              {item.suggestion ? (
                <div className="row">
                  <input
                    type="checkbox"
                    disabled={!!busy}
                    aria-label={"Include " + item.title}
                    checked={!excluded.has(item.id)}
                    onChange={(e) => toggle([item], e.target.checked)}
                  />
                  <input
                    aria-label={"Genres for " + item.title}
                    disabled={!!busy}
                    value={edits[item.id] ?? item.suggestion}
                    onChange={(e) =>
                      setEdits({ ...edits, [item.id]: e.target.value })
                    }
                  />
                </div>
              ) : (
                <span>{item.reason}</span>
              )}
            </div>
          ))}
          <footer>
            {total > data.page_size && (
              <div className="row">
                <button
                  disabled={!!busy || !page}
                  onClick={() => setPage(page - 1)}
                >
                  Previous
                </button>
                {page + 1} / {Math.ceil(total / data.page_size)}
                <button
                  disabled={!!busy || (page + 1) * data.page_size >= total}
                  onClick={() => setPage(page + 1)}
                >
                  Next
                </button>
              </div>
            )}
            {busy ? (
              <span role="status">{busy}</span>
            ) : (
              !!suggestions.length && (
                <div className="row">
                  <button
                    disabled={!selected.length}
                    onClick={() => apply("dismiss")}
                  >
                    Dismiss selected
                  </button>
                  <button
                    className="primary"
                    disabled={!selected.length}
                    onClick={() => apply("save")}
                  >
                    Save genres ({selected.length})
                  </button>
                </div>
              )
            )}
          </footer>
        </>
      )}
    </Modal>
  );
}
