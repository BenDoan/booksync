import React, { useEffect, useState } from "react";
import { X, BookOpen, LoaderCircle, Star } from "lucide-react";

export function diskSize(bytes: number) {
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let unit = 0;
  while (bytes >= 1024 && unit < units.length - 1) {
    bytes /= 1024;
    unit++;
  }
  return (
    bytes.toLocaleString(undefined, { maximumFractionDigits: 2 }) +
    " " +
    units[unit]
  );
}

export type Volume = {
  pages?: number | null;
  estimated?: number | null;
  has_read: number;
  starred: number;
  genres: string;
  id: string;
  title: string;
  author: string;
  cover: string;
  isbn: string;
  invalid: string;
  copy: string;
  isbn_ok: number;
};
export type Library = {
  books: Volume[];
  total: number;
  pages_pending?: number;
  group_count?: number;
  groups?: {
    reasons: string[];
    books: (Volume & { path: string; publisher: string; date: string })[];
  }[];
};
type ReaderIdentity = { device: string; host: string; version: string };
export type Scan = ReaderIdentity & {
  count?: number;
  at: number;
};
export function readerName(reader?: ReaderIdentity | null) {
  if (!reader) return "Reader";
  const model = reader.device.trim().replace(/^Xteink[ -]*/i, "");
  if (/^(?:boox[ -]*)?picco$/i.test(model)) return "Boox Picco";
  return /^x[34]/i.test(model) ? "Xteink " + model : reader.device;
}
export type Device = {
  phase: string;
  live?: ReaderIdentity | null;
  scan?: Scan;
  busy: boolean;
  last?: number;
  file?: string;
  progress: number;
  unit?: string;
  found?: number;
  eta?: number | null;
  size?: number;
  sent?: number;
  can_abort?: boolean;
  error: string;
  done?: number;
  total?: number;
};
export const when = (time?: number) =>
  time ? new Date(time * 1000).toLocaleString() : "Never";
export const labels: Record<string, string> = {
  invalid: "Invalid EPUBs",
  covers: "Missing covers",
  missing_genres: "Missing genres",
  isbn: "Missing or invalid ISBNs",
  capitalization: "Title capitalization",
  duplicates: "Possible duplicates",
  failed: "Failed jobs",
  ready: "Device-ready books",
};
class ConnectionError extends Error {
  constructor() {
    super(
      "Can’t reach the BookSync server. Check your connection and try again.",
    );
  }
}

export async function api<T>(
  url: string,
  body?: unknown,
  method = "POST",
): Promise<T> {
  const form = body instanceof FormData;
  const r = await fetch(
    "/api/" + url,
    body === undefined
      ? {}
      : {
          method,
          headers: form ? {} : { "Content-Type": "application/json" },
          body: form ? body : JSON.stringify(body),
        },
  ).catch(() => {
    throw new ConnectionError();
  });
  if ([502, 503, 504].includes(r.status)) throw new ConnectionError();
  if (!r.ok)
    throw Error(
      (await r.json().catch(() => null))?.detail ||
        "Request failed. Please retry.",
    );
  return r.json();
}
// Each mounted read owns one retry. Keep a single notice until all recover.
const retries = new Set<() => void>();
const listeners = new Set<() => void>();
function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
export function useReconnecting() {
  return React.useSyncExternalStore(subscribe, () => retries.size > 0);
}

export function useData<T>(
  url: string,
  version = 0,
  interval = 0,
  keepOnError = false,
) {
  // Hide results from a different search or chapter while keeping polls quiet.
  const [result, set] = useState<{ url: string; data: T | null }>();
  useEffect(() => {
    let active = true,
      t: number;
    function recovered() {
      if (retries.delete(load)) listeners.forEach((listener) => listener());
    }
    async function load() {
      let delay = interval;
      try {
        const v = await api<T>(url);
        if (active) {
          recovered();
          set({ url, data: v });
        }
      } catch (e) {
        if (!active) return;
        if (e instanceof ConnectionError) {
          if (!retries.has(load)) {
            retries.add(load);
            listeners.forEach((listener) => listener());
          }
          delay = 2000;
          // Never present cached reader controls as connected.
          if (url === "device") set({ url, data: null });
        } else {
          recovered();
          set((prev) =>
            prev?.url === url && keepOnError ? prev : { url, data: null },
          );
          notify(String(e));
        }
      } finally {
        if (active && delay) t = window.setTimeout(load, delay);
      }
    }
    load();
    return () => {
      active = false;
      recovered();
      clearTimeout(t);
    };
  }, [url, version, interval, keepOnError]);
  return result?.url === url ? result.data : undefined;
}
export function Loading({
  children,
  failed = false,
}: {
  children: React.ReactNode;
  failed?: boolean;
}) {
  return failed ? (
    <span role="alert">Couldn’t load data. Please retry.</span>
  ) : (
    <span role="status" className="loading">
      <LoaderCircle aria-hidden className="spin" />
      {children}
    </span>
  );
}
export function notify(msg: string) {
  window.dispatchEvent(new CustomEvent("notice", { detail: msg }));
}
export function Modal({
  children,
  close,
  wide = false,
  busy = false,
}: {
  children: React.ReactNode;
  close: () => void;
  wide?: boolean;
  busy?: boolean;
}) {
  useEffect(() => {
    if (busy) return;
    const esc = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
    };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [close, busy]);
  return (
    <div
      className="shade"
      onMouseDown={(e) => {
        if (!busy && e.target === e.currentTarget) close();
      }}
    >
      <section
        role="dialog"
        aria-modal="true"
        className={"modal " + (wide ? "wide" : "")}
      >
        <button
          aria-label="Close"
          disabled={busy}
          className="icon close"
          onClick={close}
        >
          <X />
        </button>
        {children}
      </section>
    </div>
  );
}
export function Cover({
  b,
}: {
  b: Pick<Volume, "id" | "cover" | "title" | "author">;
}) {
  return (
    <div className="cover">
      {b.cover ? (
        <img loading="lazy" src={"/api/cover/" + b.cover} alt="" />
      ) : (
        <div
          className="blank"
          style={{
            background: ["#29605b", "#a65d43", "#46667b", "#897041"][
              parseInt(b.id[0], 16) % 4
            ],
          }}
        >
          <BookOpen />
          <strong>{b.title}</strong>
          <small>{b.author}</small>
        </div>
      )}
    </div>
  );
}

export function StarButton({
  book,
  refresh,
  detail = false,
  disabled = false,
}: {
  book: Volume;
  refresh: () => void;
  detail?: boolean;
  disabled?: boolean;
}) {
  const [starred, setStarred] = useState(!!book.starred);
  const [saving, setSaving] = useState(false);
  useEffect(() => setStarred(!!book.starred), [book.id, book.starred]);
  async function toggle() {
    setSaving(true);
    setStarred(!starred);
    try {
      await api("starred", { ids: [book.id], starred: !starred });
      refresh();
    } catch (e) {
      setStarred(starred);
      notify(String(e));
    } finally {
      setSaving(false);
    }
  }
  const action = starred ? "Unstar" : "Star";
  return (
    <button
      type="button"
      className={detail ? "book-star" : "book-star icon"}
      aria-label={action + " " + book.title}
      title={action + " book"}
      disabled={saving || disabled}
      onClick={toggle}
    >
      <Star fill={starred ? "currentColor" : "none"} />
      {detail && action}
    </button>
  );
}
