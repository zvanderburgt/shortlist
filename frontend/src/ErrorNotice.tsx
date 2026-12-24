import { CircleAlert } from "lucide-react";
import type { ReactNode } from "react";

type Props = {
  message: string;
  summary?: string;
  children?: ReactNode;
};

function summarize(message: string) {
  const technical =
    /[\r\n]|\S{50}|^(?:TypeError:|Error:|Traceback|Failed to fetch|NetworkError|[{[<])/;
  if (message.length <= 120 && !technical.test(message)) return message;
  const first = message.match(/^.{10,100}?[.!?](?=\s)/)?.[0];
  if (first && !technical.test(first)) return first;
  return "Request failed. Check details.";
}

export function ErrorNotice({ message, summary, children }: Props) {
  const brief = summary || summarize(message);

  return (
    <div className="error-notice">
      <CircleAlert size={17} aria-hidden />
      <div className="error-copy">
        <div role="alert" aria-live="polite">
          {brief}
        </div>
        {brief !== message && (
          <details key={message}>
            <summary>Details</summary>
            <div tabIndex={0} className="error-detail">
              {message}
            </div>
          </details>
        )}
      </div>
      {children}
    </div>
  );
}
