export type EvidenceUse = "private" | "local" | "matching" | "resume";
export type SupportKind =
  "project_notes" | "master_resume" | "owner_correction";
export type SupportMapping = {
  project?: string;
  reference?: string;
  role?: string;
  correction?: string;
  fact?: string;
};
export type SupportPreview = {
  text: string;
  masked: number;
  source_hash: string;
  blocked: boolean;
  mappings: SupportMapping[];
  restrictions: string[];
  questions: number;
};
export const claimContextLimit = 4000;
export interface Claim {
  experience?: {
    anchor?: string;
    sources?: Record<
      string,
      {
        filename: string;
        quote: string;
        as_of: string | null;
        linked_at: string;
        scope_id: string;
        source_kind?: SupportKind;
      }
    >;
    support_only?: boolean;
    independent?: string;
    approved_role?: string;
    use?: EvidenceUse;
    excluded?: string[];
    correction_approval?: { text: string; rules: string[]; at: string };
    answer_history?: {
      topic: string;
      state: string;
      phrase?: string;
      ids?: string[];
      supersede: boolean;
      at: string;
    }[];
    answers?: Record<
      string,
      { state: string; phrase?: string; ids?: string[] }
    >;
  } | null;
  parent_id?: string | null;
  kind?: "heading" | "bullet" | "stack" | null;
  provenance?: string | null;
  as_of?: string | null;
  source_doc_id?: string | null;
  updated_at?: string;
  review_group?: string | null;
  review_key?: string | null;
  id: string;
  category: string;
  employer_or_context: string;
  claim_text: string;
  date_range: string | null;
  verified_by_user: boolean;
}
export interface DocumentInfo {
  has_contact?: boolean;
  source_doc_id: string;
  filename: string;
  uploaded_at: string;
  confirmed_at: string | null;
}
export interface Contact {
  full_name: string | null;
  emails: string[];
  phones: string[];
  postal_codes: string[];
  urls: string[];
}
export interface Preview extends DocumentInfo {
  redacted_text: string;
  redacted_sha256: string;
  contact_header: Contact;
  warnings: string[];
}
export type NamedPattern = { name: string; pattern: string };
export type Criteria = {
  version: 1;
  title_include: string[];
  title_exclude: string[];
  level_reject: string[];
  level_bands: string[];
  requirements: NamedPattern[];
  core: NamedPattern[];
  adjacent: NamedPattern[];
  gaps: NamedPattern[];
  allow_cities: string[];
  match_min_core_hits: number;
  match_min_score: number;
};
export type CriteriaPreset = {
  id: string;
  name: string;
  revision: number;
  criteria: Criteria;
};
export interface Profile {
  version: number;
  preferences: {
    resume_sources?: string[] | null;
    resume_contact?: string | null;
    criteria?: Criteria | null;
    target_roles: string[];
    target_locations: string[];
    min_seniority: string | null;
    max_seniority: string | null;
    work_modes: string[];
    canada_remote_ok: boolean;
    min_salary_cad: number | string | null;
    require_salary?: boolean;
    target_salary_min_cad?: number | null;
    target_salary_max_cad?: number | null;
    desired_seniority?: string[];
    preferred_work_modes?: string[];
    avoid_roles?: string[];
    work_context?: string;
    hometown?: string | null;
    commute_radius?: number | null;
    commute_unit?: "km" | "minutes";
    blocked_terms: string[];
    blocked_companies: string[];
    dealbreakers: string[];
  };
  expanded_roles: { adjacent?: string[] };
  skill_aliases: Record<string, string[]>;
}
export interface RelatedSkill {
  key: string;
  level: "covered" | "transferable" | "related";
  credit: number;
  years: number;
  reason: string;
  claim_id: string;
}
interface Skills {
  related?: Record<string, RelatedSkill>;
  matches: Record<string, string[]>;
  partial?: Record<string, string[]>;
  gaps: string[];
  ratio?: number | null;
}
export interface Assessment {
  qualification?: number | null;
  preference_fit?: number;
  role?: string;
  practical?: Record<string, boolean | null>;
  required: Skills;
  preferred: Skills;
  unknowns?: string[];
}
export const dismissalReasons = {
  role: "Wrong role",
  seniority: "Wrong seniority",
  skills: "Skills mismatch",
  compensation: "Compensation too low",
  commute: "Commute too far",
  work_mode: "Work arrangement",
  management: "Too much management",
  industry: "Wrong industry",
  timing: "Bad timing",
  other: "Other",
};
export const milestones = {
  applied: "Applied",
  screen: "Screening",
  interview: "Interview",
  offer: "Offer",
  accepted: "Accepted",
  rejected: "Rejected",
  withdrawn: "Withdrawn",
};
export interface Feedback {
  reason?: keyof typeof dismissalReasons;
  note: string;
  lower: "company" | "title" | null;
}
export interface Job {
  outcomes?: Partial<Record<keyof typeof milestones, string>>;
  tracking_revision?: number;
  submitted_variant_id?: string | null;
  submitted_version?: number | null;
  external_resume?: boolean;
  next_action?: { title: string; due: string; note: string } | null;
  activity_at?: string;
  application_state?: "in_progress" | "completed" | "dismissed";
  dismissal?: Feedback | null;
  package_built?: boolean;
  id: string;
  title: string;
  company: string;
  work_mode: string | null;
  location_raw: string | null;
  source_url: string | null;
  score: {
    profile_version: number;
    passed_hard_rules: boolean;
    final_score: number | null;
    breakdown_json: Assessment & {
      filter_reasons: string[];
      preflight?: { outcome: "passed" | "overridden"; acknowledged: string[] };
      unknowns: string[];
      points?: Record<string, number>;
      weights: Record<string, number>;
      role: string;
      commute?: {
        from: string;
        estimate: number | null;
        source: string;
        unit: string;
        target: number;
        straight_line_km: number | null;
        credit: number | null;
      } | null;
      practical: Record<string, boolean | null>;
    };
  };
}
export interface JobDetail extends Job {
  description_plain: string;
  extracted_json: Record<string, unknown>;
}
export interface Summary {
  prompt_version?: string | null;
  id: string;
  job_id: string;
  kind: "draft" | "export";
  version_num: number;
  profile_version: number;
  created_at: string;
  gap_flags_json: string[];
}
export interface Bullet {
  id: string;
  employer_or_context: string;
  proposed_text: string;
  eligible: boolean;
  issues: string[];
  originals: Claim[];
}
export interface Variant extends Summary {
  evidence_status?: "current" | "stale" | "unknown";
  tailoring_plan_json?: {
    prompt_version?: string;
    selected_claim_ids?: string[];
    parent_id?: string | null;
  };
  validation_report_json: {
    responsibilities?: {
      version: number;
      complete: boolean;
      items: {
        id: string;
        label: string;
        priority: "required" | "preferred" | "optional_tool";
        available: string;
        displayed: string;
        evidence_ids: string[];
        displayed_ids: string[];
        omission_reason?: string | null;
      }[];
    };
    bullets?: Bullet[];
    suggestions?: {
      kind: "summary" | "bullet";
      source_ids: string[];
      text: string;
    }[];
    approved_suggestions?: number[];
    automatic_suggestions?: number[];
    reviewed_indices?: number[];
    rejected_suggestions?: number;
    editorial?: string[];
    summary_source?: string | null;
    question_focus?: Record<string, string>;
    generation?: {
      mode?: "draft";
      fallback?: "source" | "partial" | null;
      master_chars?: number;
      master_reused?: boolean;
      unclassified?: number;
      context_only?: number;
      totals?: {
        attempts: number;
        failed: number;
        input_tokens: number;
        output_tokens: number;
        latency_ms: number;
        cost_usd: string;
      };
      before_cut_points?: number;
      removed_intro?: boolean;
      removed_sources?: string[];
      job_chars?: number;
      brief_chars?: number;
      unapproved?: number;
      restricted?: number;
      outcomes?: Record<string, number>;
      omitted_promotions?: number;
      pages?: { page_options: number };
      paper_points?: { Letter: number; A4: number };
      elapsed_ms?: number;
      passes?: Record<
        string,
        {
          model: string;
          prompt_version: string;
          attempts: number;
          repair: boolean;
          input_tokens: number;
          output_tokens: number;
          cost_usd: string;
          latency_ms: number;
        }
      >;
      sent: number;
      ranked: number;
      proposed: number;
      local: number;
      page_excluded: number;
      review?: "complete" | "unavailable" | "budget" | "no_draft";
      composed?: number;
      supported?: number;
      locally_filtered?: number;
      promoted?: number;
      review_gaps?: string[];
      estimated_points: number;
      limit_points: number;
    } | null;
    check_print_fit?: boolean;
    follow_ups?: { source_id: string; topic: string }[];
    choices?: {
      id: string;
      originals: Claim[];
      sent?: boolean;
      context_only?: boolean;
      ranked?: boolean;
      promoted?: boolean;
      reason?: string;
      omission?: string;
      summary_eligible?: boolean;
      wording_events?: string[];
      outcome?: string;
      group: string;
      supports: string[];
    }[];
    contact_source_doc_id?: string | null;
    skipped?: number;
  };
  rendered_html: string | null;
  rendered_markdown: string | null;
}
export interface Usage {
  daily_requests: number;
  max_daily_requests: number | null;
  daily_tokens: number;
  max_daily_tokens: number | null;
  daily_cost_usd: string;
  daily_usd_cap: string | null;
  monthly_cost_usd: string;
  monthly_usd_cap: string | null;
  recent_runs: {
    id: string;
    status: string;
    task_type: string;
    slot: "fast" | "deep" | null;
    opencode_go?: boolean;
    codex_device: boolean;
    chatgpt: boolean;
    cost_usd: string;
    prompt_version?: string | null;
    prompt_template?: string | null;
    prompt_available?: boolean;
    diagnostics?: {
      thinking: string;
      output_limit: number;
      reservation_only: boolean;
      usage_estimated?: boolean;
      reasoning_tokens: number | null;
      visible_tokens: number | null;
      finish_reason: string | null;
      first_text_ms: number | null;
      claims_extracted: number | null;
    } | null;
    latency_ms: number | null;
    model_id: string;
    input_tokens: number;
    output_tokens: number;
    created_at: string;
    error_code: string | null;
  }[];
}
export interface Data {
  highClaimLimits?: { tokens: number; seconds: number };
  locations: string[];
  profile: Profile;
  docs: DocumentInfo[];
  claims: Claim[];
  jobs: Job[];
  usage?: Usage;
}
export type Run = (label: string, fn: () => Promise<void>) => void;
export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public passwordRequired = false,
    public gatewayFailure = false,
  ) {
    super(message);
  }
}
// Poll only the accepted run. A suspended tab never needs to resubmit the document.
export async function waitForExtraction(
  id: string,
  elapsed?: (seconds: number) => void,
) {
  const started = Date.now();
  let failures = 0;
  let complete = false;
  while (true) {
    try {
      if (!complete) {
        const result = await api<{ pending: boolean }>(
          "/intake/extractions/" + id,
          undefined,
          "GET",
          AbortSignal.timeout(15000),
        );
        complete = !result.pending;
        if (complete) usageChanged();
      }
      if (complete)
        return await api<Claim[]>(
          "/claims",
          undefined,
          "GET",
          AbortSignal.timeout(15000),
        );
      failures = 0;
    } catch (error) {
      if (error instanceof ApiError && !error.gatewayFailure) throw error;
      if (document.hidden || !navigator.onLine) failures = 0;
      else if (++failures >= 3)
        throw new ApiError(
          503,
          "Lost connection while checking extraction. Reopen Shortlist to reconnect without resubmitting your resume.",
        );
    }
    await new Promise<void>((resolve) => {
      const timer = navigator.onLine
        ? window.setTimeout(wake, 1500)
        : undefined;
      function wake() {
        window.clearTimeout(timer);
        document.removeEventListener("visibilitychange", wake);
        window.removeEventListener("online", wake);
        resolve();
      }
      document.addEventListener("visibilitychange", wake);
      window.addEventListener("online", wake);
    });
    elapsed?.(Math.floor((Date.now() - started) / 1000));
  }
}

let passcode = "";
export function unlock(value: string) {
  passcode = value;
}
export const usageEvent = "shortlist:usage-changed";
export function usageChanged() {
  window.dispatchEvent(new Event(usageEvent));
}

// These requests can charge the provider even if the server returns an error.
// Background tasks signal completion separately, after polling settles.
const modelActions = new Set([
  "/jobs/manual",
  "/master",
  "/experience/ask",
  "/experience/clarify",
  "/support/review",
  "/support/batch/review",
]);

export async function api<T>(
  path: string,
  body?: unknown,
  method = body === undefined ? "GET" : "POST",
  signal?: AbortSignal,
): Promise<T> {
  const build = method === "POST" && /^\/jobs\/[^/]+\/tailor$/.test(path);
  const res = await fetch("/api" + path, {
    method,
    signal,
    // Let bodyless queue submissions finish even when the document unloads.
    keepalive: method === "POST" && body === undefined && !signal,
    headers: {
      "X-Shortlist-Client": "web",
      ...(build ? { Prefer: "respond-async" } : {}),
      ...(passcode ? { "X-Shortlist-Passcode": passcode } : {}),
      ...(body !== undefined
        ? {
            "Content-Type":
              body instanceof Blob
                ? "application/octet-stream"
                : "application/json",
          }
        : {}),
    },
    body: body instanceof Blob ? body : JSON.stringify(body),
    cache: "no-store",
    mode: "same-origin",
    redirect: "error",
  });
  // The build poller signals completion for accepted background work.
  if (
    method === "POST" &&
    res.status !== 202 &&
    (modelActions.has(path) || build)
  )
    usageChanged();
  if (res.status === 204) return undefined as T;
  if (
    res.ok &&
    /^(application\/zip|text\/markdown)\b/.test(
      res.headers?.get?.("content-type") ?? "",
    )
  )
    return (await res.blob()) as T;
  const value = await res.json().catch(() => null);
  if (!res.ok || !value) {
    const detail = Array.isArray(value?.detail)
      ? value.detail
          .map((f: { loc: string[]; msg: string }) =>
            [f.loc.slice(1).join(" "), f.msg].filter(Boolean).join(": "),
          )
          .join(". ")
      : value?.detail;
    throw new ApiError(
      res.status,
      path.startsWith("/auth/")
        ? detail || "Sign-in failed."
        : res.headers.get("WWW-Authenticate") === "ShortlistPassword"
          ? "Sign in to Shortlist."
          : res.status === 429 && !String(detail).includes("ChatGPT")
            ? path === "/connection"
              ? detail || "Test budget reached. Review the limits."
              : (path.endsWith("/tailor") || path === "/master") && detail
                ? detail + " Review your budget in Usage before trying again."
                : "Model budget reached. Review limits in Usage before trying again."
            : res.status === 401
              ? "Enter your workspace passcode."
              : detail || "Unable to load workspace. Check the API connection.",
      res.headers.get("WWW-Authenticate") === "ShortlistPassword",
      !detail && [502, 503, 504, 522, 524].includes(res.status),
    );
  }
  return value;
}
export const cost = (v: string) =>
  "$" + Number(v).toFixed(Number(v) > 0 && Number(v) < 0.01 ? 6 : 2);
export const readable = (v: string) => v.replaceAll("_", " ");
export const date = (v: string) =>
  new Date(v).toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
export const docName = (d: DocumentInfo) =>
  d.filename + " · " + date(d.uploaded_at);
