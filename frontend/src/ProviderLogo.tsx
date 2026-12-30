import { Asterisk } from "lucide-react";

export const presets = {
  "Codex · Device code": "codex",
  ChatGPT: "chatgpt",
  OpenAI: "https://api.openai.com/v1",
  Claude: "https://api.anthropic.com/v1",
  "OpenCode Go": "https://opencode.ai/inference/go/openai/v1",
  "OpenCode Console": "https://opencode.ai/inference/openai/v1",
  OpenRouter: "https://openrouter.ai/api/v1",
  Local: "http://ollama:11434/v1",
  Custom: "",
} as const;

export type PresetKey = keyof typeof presets;

export const presetOrder: PresetKey[] = [
  "Codex · Device code",
  "ChatGPT",
  "OpenAI",
  "Claude",
  "OpenCode Go",
  "OpenCode Console",
  "OpenRouter",
  "Local",
  "Custom",
];

export const providerMeta: Record<
  PresetKey,
  {
    title: string;
    subtitle: string;
    optionLabel: string;
    tone: string;
  }
> = {
  "Codex · Device code": {
    title: "ChatGPT via Codex",
    subtitle: "Device code · ChatGPT plan",
    optionLabel: "ChatGPT via Codex · Device code",
    tone: "codex",
  },
  ChatGPT: {
    title: "ChatGPT direct",
    subtitle: "Browser callback · ChatGPT plan",
    optionLabel: "ChatGPT direct · Browser callback",
    tone: "chatgpt",
  },
  OpenAI: {
    title: "OpenAI API",
    subtitle: "API key · api.openai.com",
    optionLabel: "OpenAI API · API key",
    tone: "openai",
  },
  Claude: {
    title: "Claude by Anthropic",
    subtitle: "API key · api.anthropic.com",
    optionLabel: "Claude by Anthropic · API key",
    tone: "claude",
  },
  "OpenCode Go": {
    title: "OpenCode Go",
    subtitle: "Subscription · API key",
    optionLabel: "OpenCode Go · Subscription",
    tone: "opencode-go",
  },
  "OpenCode Console": {
    title: "OpenCode Console",
    subtitle: "Pay as you go · API key",
    optionLabel: "OpenCode Console · Pay as you go",
    tone: "opencode",
  },
  OpenRouter: {
    title: "OpenRouter",
    subtitle: "Multi-model · API key",
    optionLabel: "OpenRouter",
    tone: "openrouter",
  },
  Local: {
    title: "Local (Ollama)",
    subtitle: "Keyless local server",
    optionLabel: "Local",
    tone: "local",
  },
  Custom: {
    title: "Custom endpoint",
    subtitle: "OpenAI-compatible API",
    optionLabel: "Custom",
    tone: "custom",
  },
};

export function presetForUrl(url: string): PresetKey {
  return (
    presetOrder.find((k) => presets[k] === url) ?? "Custom"
  );
}

function OpenAIMark({ size }: { size: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="currentColor"
      aria-hidden="true"
    >
      <path d="M22.282 9.821a5.985 5.985 0 0 0-.516-4.91 6.046 6.046 0 0 0-6.51-2.9A6.065 6.065 0 0 0 4.981 4.18a5.985 5.985 0 0 0-3.998 2.9 6.046 6.046 0 0 0 .743 7.097 5.98 5.98 0 0 0 .51 4.911 6.051 6.051 0 0 0 6.515 2.9A5.985 5.985 0 0 0 13.26 24a6.056 6.056 0 0 0 5.772-4.206 5.99 5.99 0 0 0 3.997-2.9 6.056 6.056 0 0 0-.747-7.073zM13.26 22.43a4.476 4.476 0 0 1-2.876-1.04l.141-.081 4.779-2.758a.795.795 0 0 0 .392-.681v-6.737l2.02 1.168a.071.071 0 0 1 .038.052v5.583a4.504 4.504 0 0 1-4.494 4.494zM3.6 18.304a4.47 4.47 0 0 1-.535-3.014l.142.085 4.783 2.759a.771.771 0 0 0 .78 0l5.843-3.369v2.332a.08.08 0 0 1-.033.062L9.74 19.95a4.5 4.5 0 0 1-6.14-1.646zM2.34 7.896a4.485 4.485 0 0 1 2.366-1.973V11.6a.766.766 0 0 0 .388.676l5.815 3.355-2.02 1.168a.076.076 0 0 1-.071 0l-4.83-2.786A4.504 4.504 0 0 1 2.34 7.896zm16.597 3.855l-5.833-3.387L15.119 7.2a.076.076 0 0 1 .071 0l4.83 2.791a4.494 4.494 0 0 1-.676 8.105v-5.678a.79.79 0 0 0-.407-.667zm2.01-3.023l-.141-.085-4.774-2.782a.776.776 0 0 0-.785 0L9.409 9.23V6.897a.066.066 0 0 1 .028-.061l4.83-2.787a4.5 4.5 0 0 1 6.68 4.66zm-12.64 4.135l-2.02-1.164a.08.08 0 0 1-.038-.057V6.075a4.5 4.5 0 0 1 7.375-3.453l-.142.08L8.704 5.46a.795.795 0 0 0-.393.681zm1.097-2.365l2.602-1.5 2.607 1.5v2.999l-2.597 1.5-2.607-1.5z" />
    </svg>
  );
}

function OpenCodeMark({ size }: { size: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
    >
      <rect
        x="3"
        y="3"
        width="18"
        height="18"
        rx="4"
        stroke="currentColor"
        strokeWidth="2.2"
      />
      <rect
        x="8"
        y="8"
        width="8"
        height="8"
        rx="1.5"
        fill="currentColor"
      />
    </svg>
  );
}

function OpenRouterMark({ size }: { size: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <circle cx="5" cy="12" r="2.2" fill="currentColor" stroke="none" />
      <path d="M7 12h3.5c2 0 3-5 5.5-5h3" />
      <path d="M16.5 4.5L19.5 7l-3 2.5" />
      <path d="M7 12h3.5c2 0 3 5 5.5 5h3" />
      <path d="M16.5 14.5L19.5 17l-3 2.5" />
    </svg>
  );
}

function LocalMark({ size }: { size: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <rect x="3" y="4" width="18" height="6" rx="2" />
      <rect x="3" y="14" width="18" height="6" rx="2" />
      <circle cx="7.5" cy="7" r="1" fill="currentColor" stroke="none" />
      <circle cx="7.5" cy="17" r="1" fill="currentColor" stroke="none" />
      <path d="M11 7h6M11 17h6" />
    </svg>
  );
}

function CustomMark({ size }: { size: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M9 7l-5 5 5 5" />
      <path d="M15 7l5 5-5 5" />
      <path d="M13.5 5l-3 14" />
    </svg>
  );
}

export function ProviderLogo({
  preset,
  size = 20,
}: {
  preset: PresetKey;
  size?: number;
}) {
  const { tone } = providerMeta[preset];
  const mark =
    preset === "OpenAI" ||
    preset === "ChatGPT" ||
    preset === "Codex · Device code" ? (
      <OpenAIMark size={size} />
    ) : preset === "Claude" ? (
      <Asterisk size={size} strokeWidth={3} aria-hidden="true" />
    ) : preset === "OpenCode Go" || preset === "OpenCode Console" ? (
      <OpenCodeMark size={size} />
    ) : preset === "OpenRouter" ? (
      <OpenRouterMark size={size} />
    ) : preset === "Local" ? (
      <LocalMark size={size} />
    ) : (
      <CustomMark size={size} />
    );
  return <span className={`provider-logo tone-${tone}`}>{mark}</span>;
}
