// Imported postings have already lost their HTML and line breaks.
const heading =
  /\b(about (?:us|the (?:role|job|team|company))|job (?:description|summary)|(?:key |your )?responsibilities|what you['’]ll (?:do|bring)|what we (?:offer|provide)|(?:minimum |required |preferred |basic )?(?:requirements|qualifications|skills)|benefits|compensation(?: and benefits)?|salary(?: range)?|how to apply)(?:\s*:|(?=\s+[•▪●]))/gi;
const highlight =
  /(\$\s?\d+(?:[,.]\d+)*[kK]?|\b\d+(?:\s*[-–]\s*\d+)?\+? years?\b)/gi;

function emphasize(text: string) {
  return text
    .split(highlight)
    .map((part, i) => (i % 2 ? <strong key={i}>{part}</strong> : part));
}

function paragraphs(text: string) {
  const blocks: string[] = [];
  for (const sentence of text.split(/(?<=[.!?])\s+(?=[A-Z])/)) {
    const last = blocks.length - 1;
    if (last < 0 || blocks[last].length + sentence.length > 400)
      blocks.push(sentence);
    else blocks[last] += " " + sentence;
  }
  return blocks;
}

export function JobDescription({ text = "" }: { text: string }) {
  if (!text.trim()) return null;
  return (
    <section className="job-description">
      <h3>Job description</h3>
      {text.split(heading).map((part, i) => {
        if (i % 2) return <h4 key={i}>{part}</h4>;
        const [intro, ...items] = part.split(
          /[•▪●]|(?:^|(?<=[.!?])\s+)[-*]\s+/,
        );
        return (
          <div key={i}>
            {intro.trim() &&
              paragraphs(intro.trim()).map((p, j) => (
                <p key={j}>{emphasize(p)}</p>
              ))}
            {items.length > 0 && (
              <ul>
                {items.map(
                  (item, j) =>
                    item.trim() && <li key={j}>{emphasize(item.trim())}</li>,
                )}
              </ul>
            )}
          </div>
        );
      })}
    </section>
  );
}
