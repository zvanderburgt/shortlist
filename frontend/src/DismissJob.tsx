import { useEffect, useRef, useState } from "react";
import type { Feedback } from "./api";

export function DismissJob({
  dismiss,
  title,
  disabled,
  active,
}: {
  active: boolean;
  dismiss: (feedback: Feedback, finish: (saved: boolean) => void) => void;
  title: string;
  disabled?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [visible, show] = useState(false);
  const [saving, wait] = useState(false);
  const [error, report] = useState(false);
  useEffect(() => {
    const dialog = ref.current;
    if (!visible || !active || !dialog || dialog.open) return;
    if (dialog.showModal) dialog.showModal();
    else dialog.open = true;
    return () => dialog.close?.();
  }, [visible, active]);
  return (
    <>
      <button
        className="ghost"
        disabled={disabled}
        onClick={() => {
          report(false);
          show(true);
        }}
      >
        Dismiss
      </button>
      {visible && (
        <dialog
          ref={ref}
          className="card"
          aria-label="Dismiss job"
          onCancel={(event) => (saving ? event.preventDefault() : show(false))}
        >
          <form
            className="stack"
            onSubmit={(event) => {
              event.preventDefault();
              const values = new FormData(event.currentTarget);
              wait(true);
              report(false);
              dismiss(
                {
                  note: String(values.get("note")).trim(),
                  lower: (values.get("lower") || null) as Feedback["lower"],
                },
                (saved) => {
                  wait(false);
                  if (saved) {
                    ref.current?.close?.();
                    show(false);
                  } else report(true);
                },
              );
            }}
          >
            <fieldset className="stack" disabled={saving}>
              <h2>Dismiss {title}?</h2>
              <label>
                Why skip this job? (optional)
                <textarea
                  name="note"
                  rows={3}
                  maxLength={500}
                  placeholder="Private note"
                />
              </label>
              <label>
                Future recommendations
                <select name="lower">
                  <option value="">Leave rankings unchanged</option>
                  <option value="title">Rank this job title lower</option>
                  <option value="company">Rank this employer lower</option>
                </select>
              </label>
              <small>
                Only your selection affects ranking. An exact match loses up to
                10 fit points on the next ranking run. Restoring the job removes
                this preference.
              </small>
              <div className="end">
                <button
                  type="button"
                  className="ghost"
                  onClick={() => show(false)}
                >
                  Cancel
                </button>
                <button>{saving ? "Dismissing…" : "Confirm dismissal"}</button>
              </div>
              {error && (
                <p role="alert">
                  Couldn’t save the dismissal. Try again or cancel.
                </p>
              )}
            </fieldset>
          </form>
        </dialog>
      )}
    </>
  );
}

export function FeedbackNote({ feedback }: { feedback?: Feedback | null }) {
  if (!feedback) return null;
  return (
    <>
      {feedback.note && (
        <p className="feedback-note">Your note · {feedback.note}</p>
      )}
      {feedback.lower && <small>Ranking lower by {feedback.lower}</small>}
    </>
  );
}
