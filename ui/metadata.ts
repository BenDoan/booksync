import { api, Volume } from "./common";
export const names = [
  "title",
  "author",
  "isbn",
  "language",
  "publisher",
  "date",
  "genres",
  "description",
] as const;
export type Fields = Record<(typeof names)[number], string>;
export type Detail = Volume &
  Fields & {
    chapters: number;
    file_size: number | null;
    suggested_title: string | null;
    path: string;
    hash: string;
    history: {
      field: string;
      value: string;
      source: string;
      url: string;
      stamp: number;
      previous: string;
    }[];
  };
export type Match = {
  pending?: boolean;
  fields: Partial<Fields>;
  url: string;
  cover: string;
  cover_error?: string | null;
  cover_status?: "available" | "missing" | "failed";
};

export type Work = {
  id: string;
  title: string;
  author: string;
  count?: number;
};
export type WorkResults = { works: Work[]; more: boolean };
export type Edition = {
  has_cover: boolean;
  id: string;
  title: string;
  publisher: string;
  date: string;
  format: string;
  language: string;
  isbn: string;
};
export type EditionResults = { editions: Edition[]; more: boolean };

export function lookupMetadata(code: string, signal?: AbortSignal) {
  return poll<Match>("lookup/" + encodeURIComponent(code.trim()), signal);
}
export function searchWorks(
  title: string,
  author: string,
  page = 1,
  signal?: AbortSignal,
) {
  return poll<WorkResults>(
    "metadata/search?" +
      new URLSearchParams({ title, author, page: String(page) }),
    signal,
  );
}
export function listEditions(work: string, page: number, signal?: AbortSignal) {
  return poll<EditionResults>(
    "metadata/works/" + encodeURIComponent(work) + "/editions?page=" + page,
    signal,
  );
}
async function poll<T>(url: string, signal?: AbortSignal) {
  for (let i = 0; i < 120; i++) {
    signal?.throwIfAborted();
    const match = await api<T & { pending?: boolean }>(url);
    if (!match.pending) return match;
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
  throw Error("Lookup queued. Try again shortly.");
}
