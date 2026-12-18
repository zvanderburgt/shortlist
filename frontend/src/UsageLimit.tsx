import { useState } from "react";

export function limitValue(fields: FormData, name: string) {
  return fields.has(`unlimited_${name}`) ? null : (fields.get(name) ?? "");
}

export function UsageLimit({
  label,
  name,
  initial,
  min = 0,
  max,
  step = 1,
  value,
  onChange,
}: {
  label: string;
  name: string;
  initial: string | number | null;
  min?: number;
  max?: number;
  step?: number | "any";
  value?: string | null;
  onChange?: (value: string | null) => void;
}) {
  const [unlimited, setUnlimited] = useState(initial === null);
  return (
    <div>
      <label>
        {label}
        <input
          type="number"
          name={name}
          min={min}
          max={max}
          step={step}
          required
          disabled={unlimited}
          {...(onChange
            ? { value: value ?? "", onChange: (e) => onChange(e.target.value) }
            : { defaultValue: initial ?? "" })}
        />
      </label>
      <label className="check">
        <input
          type="checkbox"
          name={`unlimited_${name}`}
          aria-label={`Unlimited: ${label}`}
          checked={unlimited}
          onChange={(e) => {
            setUnlimited(e.target.checked);
            onChange?.(e.target.checked ? null : String(initial ?? ""));
          }}
        />
        Unlimited
      </label>
    </div>
  );
}
