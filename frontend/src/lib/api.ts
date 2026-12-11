// Typed API client. Cookie-based session; all mutating calls send JSON.

export class ApiError extends Error {
  constructor(public status: number, public detail: unknown) {
    super(ApiError.describe(status, detail));
  }

  static describe(status: number, detail: unknown): string {
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) // FastAPI validation errors
      return detail.map((d: { loc?: unknown[]; msg?: string }) => `${String(d.loc?.at(-1) ?? "")}: ${d.msg ?? ""}`.replace(/^: /, "")).join("; ");
    return (detail as { message?: string })?.message ?? `Request failed (HTTP ${status})`;
  }
}

type Params = Record<string, string | number | boolean | undefined | null | (string | number)[]>;

export function qs(params?: Params): string {
  if (!params) return "";
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    if (Array.isArray(v)) v.forEach((x) => sp.append(k, String(x)));
    else sp.set(k, String(v));
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}

export async function api<T>(path: string, opts: { method?: string; body?: unknown; params?: Params } = {}): Promise<T> {
  const res = await fetch(`/api${path}${qs(opts.params)}`, {
    method: opts.method ?? "GET",
    credentials: "same-origin",
    headers: opts.body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
  });
  if (res.status === 204) return undefined as T;
  const data = res.headers.get("content-type")?.includes("json") ? await res.json() : await res.text();
  if (!res.ok) throw new ApiError(res.status, (data as { detail?: unknown })?.detail ?? data);
  return data as T;
}

// ---------------------------------------------------------------- types
export type User = {
  id: number; email: string; display_name: string | null; full_name: string | null;
  name_aliases: string[]; is_admin: boolean; totp_enabled: boolean; data_version: number;
};
export type AuthStatus = {
  has_users: boolean; registration_open: boolean; app_name: string;
  providers: { gmail: boolean; outlook: boolean; imap: boolean };
  imap_presets: Record<string, { host: string; port: number }>;
};
export type Account = {
  id: number; provider: string; auth_type: string; email_address: string; label: string | null;
  status: string; last_error: string | null; enabled: boolean; last_synced_at: string | null; next_sync_at: string | null;
};
export type Txn = {
  id: number; txn_datetime: string; direction: "debit" | "credit"; amount: string; currency: string;
  instrument_type: string; instrument_id: number | null; bank_name: string | null; account_last4: string | null;
  card_last4: string | null; card_network: string | null; upi_vpa: string | null; upi_app: string | null;
  reference_no: string | null; merchant_raw: string | null; merchant_normalized: string | null;
  balance_after: string | null; email_description: string | null; user_notes: string | null;
  category_id: number | null; auto_category_id: number | null; auto_category_source: string;
  auto_confidence: number | null; user_category_id: number | null; is_unassigned: boolean;
  needs_llm_category: boolean; ownership_status: string; parser_name: string | null;
  parser_confidence: number | null; source_count: number; is_reversal: boolean; excluded: boolean;
  mail_account_id: number | null; origin: "email" | "statement"; time_known: boolean;
  statement_verified: boolean; statement_import_id: number | null;
};
export type SourceEmail = {
  id: number; folder: string | null; from_address: string | null; subject: string | null;
  received_at: string | null; parse_status: string; addressee_name: string | null; ownership_status: string | null;
};
export type TxnDetail = Txn & {
  email_subject: string | null; email_from: string | null; email_body_text: string | null;
  email_received_at: string | null; sources: SourceEmail[]; statement_sources: StatementSource[];
};
export type StatementSource = {
  import_id: number; file_name: string; imported_at: string | null; txn_date: string; description: string;
  amount: string; balance: string | null; page: number | null; action: string | null;
};
export type Page<T> = { items: T[]; total: number; page: number; page_size: number };
export type Category = { id: number; name: string; kind: string; color: string | null; parent_id: number | null; hints: string[]; is_system: boolean };
export type Rule = { id: number; field: string; match_type: string; pattern: string; category_id: number; priority: number; source: string; enabled: boolean };
export type Instrument = { id: number; bank_name: string; instrument_type: string; last4: string; card_network: string | null; nickname: string | null; owner_verified: boolean };
export type Summary = { spent: number; received: number; net: number; count: number; unassigned: number; first_txn: string | null; last_txn: string | null };
export type Series = { granularity: string; group_by: string; keys: string[]; periods: { start: string; label: string; values: Record<string, number>; count: number }[] };
export type BreakdownRow = { key: string | number; label: string; amount: number; count: number; color: string | null };
export type FilterOptions = {
  banks: string[]; instruments: { id: number; label: string; type: string }[];
  categories: { id: number; name: string; color: string | null; kind: string }[];
  mail_accounts: { id: number; label: string; provider: string }[]; instrument_types: string[];
};
export type ReviewEmail = {
  id: number; mail_account_id: number; folder: string | null; from_address: string | null; subject: string | null;
  received_at: string | null; parse_status: string; parse_error: string | null; addressee_name: string | null;
  ownership_status: string | null; body_text: string | null;
};
export type JobAccount = {
  mail_account_id: number | null; status: string; started_at: string; finished_at: string | null;
  emails_listed: number; emails_new: number; emails_matched: number; txns_created: number; txns_updated: number;
  duplicates: number; not_owner: number; ignored: number; parse_failures: number; error: string | null;
};
export type Job = {
  id: number; job_type: string; trigger: string; user_id: number | null; mail_account_id: number | null;
  status: string; requested_at: string; started_at: string | null; finished_at: string | null;
  duration_ms: number | null; error: string | null; summary: Record<string, number>; accounts: JobAccount[];
};
export type SettingsPayload = { effective: Record<string, unknown>; overrides: Record<string, unknown>; server: Record<string, unknown> };

// ---------------------------------------------------------------- statements
export type StatementRow = {
  id: number; row_index: number; page: number | null; txn_date: string; value_date: string | null; description: string;
  reference_no: string | null; direction: "debit" | "credit"; amount: string; balance: string | null;
  instrument_type: string; merchant_raw: string | null; upi_vpa: string | null; issues: string[]; include: boolean;
  status: "new" | "matched" | "duplicate"; match_reason: string | null; match_transaction_id: number | null;
  action: "created" | "merged" | "duplicate" | "skipped" | null; transaction_id: number | null;
  match: { id: number; txn_datetime: string; time_known: boolean; merchant_normalized: string | null; email_from: string | null; origin: string; instrument_type: string } | null;
};
export type StatementImport = {
  id: number; status: "preview" | "imported" | "undone"; created_at: string; file_name: string; file_type: string;
  file_size: number; was_encrypted: boolean; page_count: number | null; engine: string | null;
  statement_kind: "account" | "credit_card"; bank_name: string | null; last4: string | null; instrument_id: number | null;
  holder_name: string | null; holder_matches: boolean | null; period_start: string | null; period_end: string | null;
  balance_checked: number; balance_ok: number; counts: Record<string, number>; warnings: string[];
  imported_at: string | null; undone_at: string | null;
};
export type StatementDetail = StatementImport & { rows: StatementRow[] };
