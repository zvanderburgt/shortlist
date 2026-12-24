import { ErrorNotice } from "./ErrorNotice";
/// <reference types="vite/client" />
import { useRef, useState } from "react";
import { Copy, FilePlus2, Plus } from "lucide-react";
import { ApiError } from "./api";
import { readMaterial, references } from "./SupportingImport";
import prompt from "./repository-experience-prompt.md?raw";

export type Note = {
  filename: string;
  text: string;
  kind: "project_notes" | "master_resume" | "agent_report" | "owner";
};
export type Source = Note & { id: number; error?: string };

export const fileTypes = ".pdf,.docx,.md,.txt";
export const fileHelp =
  "PDF with selectable text (up to 30 pages), DOCX, Markdown or plain text. Up to 5 MiB and 200,000 characters per file.";

export async function readSource(file: File) {
  if (!/\.(pdf|docx|md|txt)$/i.test(file.name))
    throw new ApiError(422, "Choose PDF, DOCX, Markdown or plain text.");
  const text = await readMaterial(file);
  if (!text.trim()) throw new ApiError(422, "This file has no readable text.");
  if (text.length > 200000)
    throw new ApiError(
      422,
      "Split this file into parts under 200,000 characters.",
    );
  return text;
}

export function ExperienceSources({
  sources,
  change,
  destination,
  reading,
  setReading,
}: {
  sources: Source[];
  change: (items: Source[]) => void;
  destination: string;
  reading: string;
  setReading: (filename: string) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const serial = useRef(Math.max(0, ...sources.map((s) => s.id)));
  const [clipboard, setClipboard] = useState<"copied" | "manual">();
  async function read(files: File[]) {
    const next = [...sources];
    for (const file of files) {
      setReading(file.name);
      const row: Source = {
        id: ++serial.current,
        filename: file.name.slice(0, 255),
        text: "",
        kind: "project_notes",
      };
      try {
        row.text = await readSource(file);
      } catch (error) {
        row.error =
          error instanceof ApiError
            ? error.message
            : "Couldn't read the file. Try again or paste the text.";
      }
      next.push(row);
      change([...next]);
    }
    setReading("");
  }
  async function copy() {
    try {
      await navigator.clipboard.writeText(prompt);
      setClipboard("copied");
    } catch {
      setClipboard("manual");
    }
  }
  return (
    <section className="stack">
      <div>
        <h3>Do you have any supporting documents?</h3>
        <p>
          Include project notes, a master résumé or a coding agent’s report.
          These supplement your experience. Shortlist reads files on this device
          or server and never follows links.
        </p>
      </div>
      <div className="row source-actions">
        <input
          hidden
          ref={input}
          type="file"
          accept={fileTypes}
          multiple
          aria-label="Supporting files"
          onChange={(e) => {
            const files = Array.from(e.target.files ?? []);
            e.target.value = "";
            void read(files);
          }}
        />
        <button
          type="button"
          className="secondary"
          onClick={() => input.current?.click()}
        >
          <FilePlus2 size={16} />
          Add files
        </button>
        <button
          type="button"
          className="secondary"
          onClick={() => {
            const id = ++serial.current;
            change([
              ...sources,
              {
                id,
                filename: "Pasted notes " + id + ".md",
                text: "",
                kind: "project_notes",
              },
            ]);
          }}
        >
          <Plus size={16} />
          Paste notes
        </button>
        <button type="button" className="secondary" onClick={copy}>
          <Copy size={16} />
          Copy prompt for my coding agent
        </button>
      </div>
      <small>
        {fileHelp} Review the returned Markdown before uploading or pasting it.
        Mark it as an agent report so you can confirm your own contribution.
      </small>
      {clipboard === "copied" && (
        <p role="status">Prompt copied. Paste it into your coding agent.</p>
      )}
      {clipboard === "manual" && (
        <label>
          Copy this prompt manually
          <textarea
            readOnly
            rows={8}
            value={prompt}
            onFocus={(e) => e.target.select()}
          />
        </label>
      )}
      {reading && <p role="status">Reading {reading}…</p>}
      {sources.map((row) => {
        const update = (part: Partial<Source>) =>
          change(
            sources.map((item) =>
              item.id === row.id ? { ...item, ...part } : item,
            ),
          );
        const links = references(
          row.text,
          sources.filter((s) => s.text.trim()).map((s) => s.filename),
        );
        return (
          <details key={row.id} className="inset" open>
            <summary>
              {row.filename} ·{" "}
              {row.error
                ? "Couldn’t read file"
                : row.text.trim()
                  ? "Ready for review"
                  : "Needs text"}
            </summary>
            <div className="stack">
              {row.error && (
                <ErrorNotice
                  message={row.error}
                  summary="Paste the text below or remove this file."
                />
              )}
              <small>Destination · {destination}</small>
              <label>
                Document type
                <select
                  value={row.kind}
                  onChange={(e) =>
                    update({ kind: e.target.value as Note["kind"] })
                  }
                >
                  <option value="project_notes">Project notes</option>
                  <option value="master_resume">Master résumé</option>
                  <option value="agent_report">Agent report</option>
                </select>
              </label>
              <label>
                Text from {row.filename}
                <textarea
                  rows={6}
                  maxLength={200000}
                  value={row.text}
                  onChange={(e) =>
                    update({ text: e.target.value, error: undefined })
                  }
                />
              </label>
              {links.length > 0 && (
                <div>
                  <strong>Linked notes in this upload</strong>
                  <ul>
                    {links.map((link) => (
                      <li key={link}>{link}</li>
                    ))}
                  </ul>
                  <small>
                    Use Add files to include missing notes. Rename ambiguous
                    files before uploading.
                  </small>
                </div>
              )}
              <div className="end">
                <button
                  type="button"
                  className="secondary danger-text"
                  onClick={() => change(sources.filter((s) => s.id !== row.id))}
                >
                  Remove {row.filename}
                </button>
              </div>
            </div>
          </details>
        );
      })}
    </section>
  );
}
