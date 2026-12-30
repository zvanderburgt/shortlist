import { useLayoutEffect, useRef, useState } from "react";
import { MessageSquareText, Send, Sparkles, X } from "lucide-react";
import { ErrorNotice } from "./ErrorNotice";

export type DeepReply = { reply: string; wording: string | null };
export type Thread = {
  answer?: string;
  history?: (DeepReply & { answer: string })[];
  error?: string;
  sending?: boolean;
  initiallyOpen?: boolean;
};

export function Question({
  reason,
  respond,
  open = false,
  disabled,
}: {
  reason: string;
  respond: () => void;
  open?: boolean;
  disabled?: boolean;
}) {
  return (
    <div className="warning spread master-question">
      <span>{reason}</span>
      <button
        type="button"
        className="secondary"
        aria-haspopup="dialog"
        aria-expanded={open}
        disabled={disabled}
        onClick={respond}
      >
        <MessageSquareText size={15} aria-hidden />
        Respond
      </button>
    </div>
  );
}

// Keep both the text and its warning visible when possible. On short screens
// (including the software keyboard), keep the composer inside the viewport.
function position(panel: HTMLElement, warning: HTMLElement) {
  const viewport = window.visualViewport;
  const top = (viewport?.offsetTop ?? 0) + 10;
  const bottom = top + (viewport?.height ?? window.innerHeight) - 20;
  const left = (viewport?.offsetLeft ?? 0) + 10;
  const right = left + (viewport?.width ?? window.innerWidth) - 20;
  const anchor = warning.getBoundingClientRect();
  const start = warning.closest("form")!.getBoundingClientRect().top;
  const below = bottom - anchor.bottom - 8;
  const above = start - top - 8;
  const roomAbove = above >= 260 ? start : anchor.top;
  const up =
    below < 360 &&
    (above > below || (below < 260 && roomAbove - top - 8 > below));
  const edge = up ? roomAbove - 8 : anchor.bottom + 8;
  const height = Math.min(
    360,
    bottom - top,
    Math.max(230, up ? edge - top : bottom - edge),
  );
  panel.style.maxHeight = height + "px";
  panel.style.maxWidth = right - left + "px";
  panel.style.left =
    Math.max(left, Math.min(anchor.right, right) - panel.offsetWidth) + "px";
  panel.style.top =
    Math.max(
      top,
      Math.min(
        bottom - panel.offsetHeight,
        up ? edge - panel.offsetHeight : edge,
      ),
    ) + "px";
}

export function Clarification({
  reason,
  text,
  thread,
  change,
  send,
  apply,
}: {
  reason: string;
  text: string;
  thread: Thread;
  change: (thread: Thread) => void;
  send: () => void;
  apply: (text: string) => void;
}) {
  const { answer = "", history = [], error, sending } = thread;
  const [open, setOpen] = useState(!!thread.initiallyOpen);
  const wrapper = useRef<HTMLDivElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const log = useRef<HTMLDivElement>(null);
  const field = useRef<HTMLTextAreaElement>(null);
  const ready = !sending && !!answer.trim() && !!text.trim();
  function close() {
    setOpen(false);
    wrapper.current?.querySelector("button")?.focus({ preventScroll: true });
  }

  useLayoutEffect(() => {
    if (!open) return;
    const root = wrapper.current!;
    const dialog = panel.current!;
    const warning = root.firstElementChild as HTMLElement;
    const place = () => position(dialog, warning);
    function outside(event: Event) {
      if (!root.contains(event.target as Node)) setOpen(false);
    }
    place();
    field.current?.focus({ preventScroll: true });
    const observer =
      typeof ResizeObserver !== "undefined" && new ResizeObserver(place);
    if (observer) {
      observer.observe(dialog);
      observer.observe(warning);
    }
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place);
    window.visualViewport?.addEventListener("resize", place);
    window.visualViewport?.addEventListener("scroll", place);
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    return () => {
      if (observer) observer.disconnect();
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place);
      window.visualViewport?.removeEventListener("resize", place);
      window.visualViewport?.removeEventListener("scroll", place);
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
    };
  }, [open]);

  useLayoutEffect(() => {
    if (log.current) log.current.scrollTop = log.current.scrollHeight;
  }, [open, history.length, sending, error]);

  return (
    <div ref={wrapper}>
      <Question reason={reason} open={open} respond={() => setOpen(!open)} />
      {open && (
        <div
          ref={panel}
          role="dialog"
          aria-label="Chat with Deep"
          className="master-chat"
          onKeyDown={(event) => {
            event.stopPropagation();
            if (event.key === "Escape") {
              event.preventDefault();
              close();
            } else if (
              event.target === field.current &&
              event.key === "Enter" &&
              (event.ctrlKey || event.metaKey)
            ) {
              event.preventDefault();
              if (ready) send();
            }
          }}
        >
          <div className="spread">
            <strong className="row">
              <Sparkles size={16} aria-hidden />
              Chat with Deep
            </strong>
            <button
              type="button"
              className="ghost"
              aria-label="Close chat"
              onClick={close}
            >
              <X size={18} />
            </button>
          </div>
          <div
            className="master-messages"
            ref={log}
            role="log"
            aria-label="Conversation"
          >
            <p>{reason}</p>
            {history.map(({ answer, reply, wording }, index) => (
              <div key={index}>
                <p className="master-answer">{answer}</p>
                <p>{reply}</p>
                {wording && (
                  <div className="master-proposal">
                    <p>{wording}</p>
                    {wording === text ? (
                      <small>In the editor</small>
                    ) : (
                      <button
                        type="button"
                        className="secondary"
                        disabled={sending}
                        onClick={() => {
                          setOpen(false);
                          apply(wording);
                        }}
                      >
                        Use this wording
                      </button>
                    )}
                  </div>
                )}
              </div>
            ))}
            {sending && <p role="status">Waiting for Deep…</p>}
            {error && <ErrorNotice message={error} />}
            {!text.trim() && (
              <small>Add wording to the editor before sending.</small>
            )}
          </div>
          <div className="row">
            <textarea
              ref={field}
              rows={2}
              maxLength={2000}
              value={answer}
              readOnly={sending}
              aria-label="Reply to Deep"
              aria-describedby="master-reply-help"
              placeholder={
                history.length
                  ? "Refine the wording…"
                  : "Answer in your own words…"
              }
              onChange={(e) =>
                change({ ...thread, answer: e.target.value, error: "" })
              }
            />
            <button
              type="button"
              aria-label="Send to Deep"
              title="Send to Deep"
              disabled={!ready}
              onClick={send}
            >
              <Send size={17} />
            </button>
          </div>
          <small id="master-reply-help">
            Sends this wording, question and recent chat to Deep, even for a
            private entry. Charges may apply.
          </small>
        </div>
      )}
    </div>
  );
}
