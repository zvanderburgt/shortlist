export function tailorPath(id: string, fullDraft = false) {
  return "/jobs/" + id + "/tailor" + (fullDraft ? "?mode=draft" : "");
}

export function ResumeMode({
  checked,
  change,
}: {
  checked: boolean;
  change: (enabled: boolean) => void;
}) {
  return (
    <div>
      <label className="check">
        <input
          type="checkbox"
          checked={checked}
          onChange={(e) => change(e.target.checked)}
        />
        Full draft (experimental)
      </label>
      {checked && (
        <p>
          Deep builds or reuses a master of all resume-approved experience and
          skills, then writes for the shorter job posting. A separate request
          checks rewritten lines. If the page is too long, Deep chooses what to
          remove. This can cost more. Contact details and education stay local.
        </p>
      )}
    </div>
  );
}
