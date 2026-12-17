import { useEffect, useRef, useState } from "react";
import type { Feedback } from "./api";

export function DismissJob({
  dismiss,
  title,
  disabled,
}: {
  dismiss: (feedback: Feedback) => void;
  title: string;
  disabled?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [visible, show] = useState(false);
  useEffect(() => {
    const dialog = ref.current;
    if (!visible || !dialog || dialog.open) return;
    if (dialog.showModal) dialog.showModal();
    else dialog.open = true;
  }, [visible]);
  return (
    <>
      <button className="ghost" disabled={disabled} onClick={() => show(true)}>
        Dismiss
      </button>
      {visible && (
        <dialog
          ref={ref}
          className="card"
          aria-label="Dismiss job"
          onCancel={() => show(false)}
        >
          <form
            className="stack"
            onSubmit={(event) => {
              event.preventDefault();
              const values = new FormData(event.currentTarget);
              show(false);
              dismiss({
                note: String(values.get("note")).trim(),
                lower: (values.get("lower") || null) as Feedback["lower"],
              });
            }}
          >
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
              Only your selection affects ranking. An exact match loses up to 10
              fit points on the next ranking run. Restoring the job removes this
              preference.
            </small>
            <div className="end">
              <button
                type="button"
                className="secondary"
                onClick={() => show(false)}
              >
                Cancel
              </button>
              <button>Confirm dismissal</button>
            </div>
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
