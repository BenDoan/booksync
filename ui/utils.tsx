import { Download, Printer } from "lucide-react";
import { Loading, useData } from "./common";

function downloadTitles(titles: string[]) {
  const file = new Blob([titles.join("\n") + "\n"], {
    type: "text/plain;charset=utf-8",
  });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(file);
  link.download = "book-titles.txt";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export function Utils({ version }: { version: number }) {
  const titles = useData<string[]>("book-titles", version);
  return (
    <>
      <h1>Utils</h1>
      <section className="panel title-report" aria-label="Book titles">
        <div className="between">
          <div className="row">
            <h2>Book titles</h2>
            {titles && (
              <span className="count">
                {titles.length.toLocaleString()}{" "}
                {titles.length === 1 ? "book" : "books"}
              </span>
            )}
          </div>
          {!!titles?.length && (
            <div className="row">
              <button onClick={() => downloadTitles(titles)}>
                <Download /> Download .txt
              </button>
              <button className="primary" onClick={() => window.print()}>
                <Printer /> Print titles
              </button>
            </div>
          )}
        </div>
        {!titles ? (
          <Loading failed={titles === null}>Loading titles…</Loading>
        ) : titles.length ? (
          <ul>
            {titles.map((title, index) => (
              <li key={index}>{title}</li>
            ))}
          </ul>
        ) : (
          <p>Add books to your library to see their titles here.</p>
        )}
      </section>
    </>
  );
}
