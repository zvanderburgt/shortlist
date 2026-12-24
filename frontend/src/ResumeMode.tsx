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
          Send all resume-approved experience and skills, grouped by project, to
          the Deep model with a shorter job posting. A separate request checks
          rewritten lines. This can cost more. Contact details and education
          stay local.
        </p>
      )}
    </div>
  );
}
