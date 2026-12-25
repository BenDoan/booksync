import { useRef, useState } from "react";
import { notify } from "./common";

function bytes(value: number) {
  if (value < 1024) return value + " B";
  if (value < 1048576) return (value / 1024).toFixed(1) + " KB";
  return (value / 1048576).toFixed(2) + " MB";
}

export function UploadMeter({
  sent,
  size,
  eta,
  finishing,
}: {
  sent: number;
  size: number;
  eta?: number | null;
  finishing: string;
}) {
  const seconds = Math.ceil(eta ?? 0);
  return (
    <>
      <progress aria-label="Upload progress" max={size || 1} value={sent} />
      <small>
        {bytes(sent)} of {bytes(size)} ·{" "}
        {sent >= size
          ? finishing
          : eta == null
            ? "Estimating time…"
            : seconds < 60
              ? "About " + Math.max(1, seconds) + "s remaining"
              : "About " + Math.ceil(seconds / 60) + " min remaining"}
      </small>
    </>
  );
}

type Transfer = {
  name: string;
  index: number;
  count: number;
  sent: number;
  size: number;
  eta?: number;
  stopping?: boolean;
};

export function useLibraryUpload(onComplete: () => void) {
  const [current, setCurrent] = useState<Transfer>();
  const stop = useRef<AbortController | null>(null);
  async function add(files: FileList) {
    const queue = Array.from(files);
    if (stop.current || !queue.length) return;
    const ctl = new AbortController();
    stop.current = ctl;
    let ok = 0,
      skipped = 0,
      bad = 0;
    try {
      for (const [i, file] of queue.entries()) {
        if (ctl.signal.aborted) break;
        const base = {
          name: file.name,
          index: i + 1,
          count: queue.length,
          size: file.size,
          sent: 0,
        };
        setCurrent(base);
        try {
          const result = await sendFile(file, ctl.signal, (sent, eta) =>
            setCurrent({ ...base, sent, eta }),
          );
          if (result === "duplicate") skipped++;
          else if (result === "added") ok++;
          else bad++;
        } catch {
          if (ctl.signal.aborted) break;
          bad++;
        }
      }
    } finally {
      stop.current = null;
      setCurrent(undefined);
      onComplete();
      notify(
        (ctl.signal.aborted ? "Upload stopped · " : "") +
          ok +
          " added" +
          (skipped
            ? " · " +
              skipped +
              (skipped === 1 ? " duplicate skipped" : " duplicates skipped")
            : "") +
          (bad
            ? " · " + bad + " failed or unreadable. Check library health."
            : ""),
      );
    }
  }
  function cancel() {
    stop.current?.abort();
    setCurrent((prev) => prev && { ...prev, stopping: true });
  }
  const panel = current && (
    <div className="toast upload-panel" role="status">
      <div className="between">
        <strong>
          {current.stopping ? "Stopping…" : "Uploading"} · {current.index} of{" "}
          {current.count}
        </strong>
        {(current.sent < current.size || current.index < current.count) && (
          <button disabled={current.stopping} onClick={cancel}>
            {current.sent < current.size
              ? "Cancel upload"
              : "Stop after this file"}
          </button>
        )}
      </div>
      <div>{current.name}</div>
      <UploadMeter {...current} finishing="Processing EPUB…" />
    </div>
  );
  return { add, upload: panel };
}

// FastAPI reads the complete multipart body before importing. Once the body
// has been sent, wait for the result and skip the rest of the batch on stop.
function sendFile(
  file: File,
  signal: AbortSignal,
  report: (sent: number, eta?: number) => void,
) {
  return new Promise<"added" | "duplicate" | "failed">((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("POST", "/api/books");
    request.responseType = "json";
    const start = performance.now();
    const cancel = () => request.abort();
    const committed = () => signal.removeEventListener("abort", cancel);
    signal.addEventListener("abort", cancel, { once: true });
    request.upload.onprogress = ({ loaded, total, lengthComputable }) => {
      if (!lengthComputable || !loaded) return;
      if (loaded === total) committed();
      report(
        Math.floor((file.size * loaded) / total),
        (((performance.now() - start) / 1000) * (total - loaded)) / loaded,
      );
    };
    request.upload.onload = () => {
      committed();
      report(file.size, 0);
    };
    request.onloadend = committed;
    request.onabort = request.onerror = () =>
      reject(new Error("Upload interrupted"));
    request.onload = () => {
      if (
        request.status < 200 ||
        request.status >= 300 ||
        !request.response ||
        request.response.invalid
      ) {
        resolve("failed");
      } else {
        resolve(request.response.duplicate ? "duplicate" : "added");
      }
    };
    const form = new FormData();
    form.append("file", file);
    request.send(form);
  });
}
