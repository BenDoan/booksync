import { ChevronRight } from "lucide-react";
import { api } from "./common";
import { names, type Fields, type Detail, type Match } from "./metadata";
export type Field = (typeof names)[number] | "cover";
export type Proposal = {
  current: Detail;
  match: Match;
  source: string;
  edits: Partial<Fields>;
  changes: Field[];
  selected: Field[];
};
export const fieldNames: Field[] = [...names, "cover"];
export const label = (k: Field) =>
  k === "isbn" ? "ISBN" : k[0].toUpperCase() + k.slice(1);

export function proposal(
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
  const selected = changes.filter(
    (k) => k !== "genres" || !current.genres || edits.genres !== undefined,
  );
  return { current, source, match, edits, changes, selected };
}

// Choosing an edition explicitly replaces any typed ISBN, while keeping other edits.
export function editionProposal(
  current: Detail,
  id: string,
  match: Match,
  edits: Partial<Fields>,
) {
  const keep = { ...edits };
  if (match.fields.isbn) delete keep.isbn;
  return proposal(current, id, match, keep);
}

export function editField(
  p: Proposal,
  key: keyof Fields,
  value: string,
): Proposal {
  const edits = { ...p.edits, [key]: value };
  const next = proposal(p.current, p.source, p.match, edits);
  next.selected = next.changes.filter(
    (k) => k === key || p.selected.includes(k),
  );
  return next;
}

export async function apply(p: Proposal) {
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

export function CoverNotice({ p }: { p: Proposal }) {
  const status = p.match.cover_status;
  if (status !== "missing" && status !== "failed") return null;
  return (
    <div className="warning">
      {status === "missing"
        ? "No cover found on Open Library for this edition."
        : `Couldn’t load the cover from Open Library. ${p.match.cover_error || "Try again later."}`}
      {p.current.cover && " Your current cover will be kept."}
    </div>
  );
}

export function EditFields({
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
              <input
                {...props}
                placeholder={
                  k === "genres" ? "Separate genres with semicolons" : undefined
                }
              />
            )}
          </div>
        );
      })}
    </div>
  );
}
