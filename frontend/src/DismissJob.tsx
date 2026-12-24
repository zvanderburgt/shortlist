import { useEffect, useRef, useState } from "react";
import { dismissalReasons, type Feedback } from "./api";

export function DismissJob({
  dismiss,
  title,
  disabled,
  bulk = false,
  active,
}: {
  active: boolean;
  dismiss: (feedback: Feedback, finish: (saved: boolean) => void) => void;
  title: string;
  disabled?: boolean;
  bulk?: boolean;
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
        {bulk ? "Dismiss selected" : "Dismiss"}
      </button>
      {visible && (
        <dialog
          ref={ref}
          className="card dismiss-dialog"
          aria-label={bulk ? "Dismiss selected jobs" : "Dismiss job"}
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
                  reason: (values.get("reason") ||
                    undefined) as Feedback["reason"],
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
              {bulk && <p>These choices apply to every selected job.</p>}
              <label>
                Main reason (optional)
                <select name="reason">
                  <option value="">Choose a reason</option>
                  {Object.entries(dismissalReasons).map(([key, label]) => (
                    <option key={key} value={key}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Why skip {bulk ? "these jobs" : "this job"}? (optional)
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
                  <option value="title">
                    {bulk
                      ? "Rank selected job titles lower"
                      : "Rank this job title lower"}
                  </option>
                  <option value="company">
                    {bulk
                      ? "Rank selected employers lower"
                      : "Rank this employer lower"}
                  </option>
                </select>
              </label>
              <small>
                Reasons help identify patterns locally. Choosing a lower ranking
                reduces priority for exact matches by up to 10 points on the
                next ranking run. Restoring the job removes this preference.
              </small>
            </fieldset>
            <div className="end">
              <button
                disabled={saving}
                type="button"
                className="ghost"
                onClick={() => show(false)}
              >
                Cancel
              </button>
              <button disabled={saving}>
                {saving ? "Dismissing…" : "Confirm dismissal"}
              </button>
            </div>
            {error && (
              <p role="alert">
                Couldn’t save the dismissal. Try again or cancel.
              </p>
            )}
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
      {feedback.reason && <small>{dismissalReasons[feedback.reason]}</small>}
      {feedback.note && (
        <p className="feedback-note">Your note · {feedback.note}</p>
      )}
      {feedback.lower && <small>Ranking lower by {feedback.lower}</small>}
    </>
  );
}
