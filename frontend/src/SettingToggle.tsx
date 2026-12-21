import { useId, type ComponentProps, type ReactNode } from "react";

export function SettingToggle({
  title,
  description,
  ...input
}: Omit<ComponentProps<"input">, "type" | "title"> & {
  title: string;
  description?: ReactNode;
}) {
  const id = useId();
  return (
    <label className="setting-toggle">
      <span id={id}>{title}</span>
      <input
        {...input}
        type="checkbox"
        aria-labelledby={id}
        aria-describedby={description ? id + "-help" : undefined}
      />
      {description && <small id={id + "-help"}>{description}</small>}
    </label>
  );
}
