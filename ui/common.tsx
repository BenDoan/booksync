import React, { useEffect, useState } from "react";
import { X, BookOpen, LoaderCircle } from "lucide-react";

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
  return reader
    ? "Xteink " + reader.device.replace(/^Xteink[ -]*/i, "")
    : "Reader";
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
  isbn: "Missing or invalid ISBNs",
  capitalization: "Title capitalization",
  duplicates: "Possible duplicates",
  failed: "Failed jobs",
  ready: "Device-ready books",
};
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
  );
  if (!r.ok)
    throw Error(
      (await r.json().catch(() => null))?.detail ||
        "Request failed. Please retry.",
    );
  return r.json();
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
    async function load() {
      try {
        const v = await api<T>(url);
        if (active) set({ url, data: v });
      } catch (e) {
        if (active) {
          set((prev) =>
            prev?.url === url && keepOnError ? prev : { url, data: null },
          );
          notify(String(e));
        }
      } finally {
        if (active && interval) t = window.setTimeout(load, interval);
      }
    }
    load();
    return () => {
      active = false;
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
