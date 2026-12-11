import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type ReactNode } from "react";
import { useSearchParams } from "react-router-dom";
import { Badge, Card, ErrorNote, Icon, Spinner, StatusPill } from "../components/ui";
import { api, type Account, type AuthStatus, type Category, type Instrument, type Rule, type User } from "../lib/api";
import { useApp } from "../lib/context";
import { INSTRUMENT_LABEL, relTime } from "../lib/format";

const TABS = [
  { id: "profile", label: "Profile & name" },
  { id: "mailboxes", label: "Mailboxes" },
  { id: "categories", label: "Categories & rules" },
  { id: "instruments", label: "Cards & accounts" },
  { id: "preferences", label: "Preferences" },
  { id: "security", label: "Security" },
];

export function Settings() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "profile";
  return (
    <div className="space-y-5">
      <h1 className="text-xl font-semibold tracking-tight">Settings</h1>
      <div className="flex gap-1 overflow-x-auto border-b border-line">
        {TABS.map((t) => (
          <button key={t.id} onClick={() => setSp({ tab: t.id })}
            className={`-mb-px shrink-0 border-b-2 px-3 py-2 text-sm font-medium ${tab === t.id ? "border-accent text-ink" : "border-transparent text-ink-2 hover:text-ink"}`}>
            {t.label}
          </button>
        ))}
      </div>
      {tab === "profile" && <Profile />}
      {tab === "mailboxes" && <Mailboxes />}
      {tab === "categories" && <Categories />}
      {tab === "instruments" && <Instruments />}
      {tab === "preferences" && <Preferences />}
      {tab === "security" && <Security />}
    </div>
  );
}

function Saved({ show }: { show: boolean }) {
  return show ? <span className="flex items-center gap-1 text-xs text-good"><Icon name="check" className="h-3.5 w-3.5" />Saved</span> : null;
}

// ------------------------------------------------------------------ profile
function Profile() {
  const { user } = useApp();
  const qc = useQueryClient();
  const [form, setForm] = useState({ display_name: user.display_name ?? "", full_name: user.full_name ?? "", aliases: user.name_aliases.join("\n") });
  const save = useMutation({
    mutationFn: () => api<User>("/auth/me", { method: "PATCH", body: { display_name: form.display_name, full_name: form.full_name, name_aliases: form.aliases.split("\n") } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["me"] }),
  });
  return (
    <Card title="Who you are">
      <div className="grid max-w-xl gap-4">
        <div><label className="label" htmlFor="dn">Display name</label><input id="dn" className="input" value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} /></div>
        <div>
          <label className="label" htmlFor="fn">Full name, as your bank writes it</label>
          <input id="fn" className="input" placeholder="Kambaloori Prasanna Kumar" value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} />
        </div>
        <div>
          <label className="label" htmlFor="al">Other ways your name appears (one per line)</label>
          <textarea id="al" className="input h-28 py-2" placeholder={"Prasanna\nK Prasanna Kumar\nPrasanna Kumar K"} value={form.aliases} onChange={(e) => setForm({ ...form, aliases: e.target.value })} />
          <p className="mt-1.5 text-xs text-ink-2">
            Alerts addressed to another person (“Dear Ramesh…”) are skipped and listed under Review. Initials, word order, short typos and
            truncated names are matched automatically, so “K Prasanna Kumar” and “PRASANNA KUMAR KAMBAL” already match the full name above.
          </p>
        </div>
        <div className="flex items-center gap-3"><button className="btn-primary" onClick={() => save.mutate()} disabled={save.isPending}>Save</button><Saved show={save.isSuccess} /><ErrorNote error={save.error} /></div>
      </div>
    </Card>
  );
}

// ------------------------------------------------------------------ mailboxes
function Mailboxes() {
  const qc = useQueryClient();
  const [sp] = useSearchParams();
  const status = useQuery({ queryKey: ["auth-status"], queryFn: () => api<AuthStatus>("/auth/status") });
  const accounts = useQuery({ queryKey: ["accounts"], queryFn: () => api<Account[]>("/accounts") });
  const [imap, setImap] = useState({ preset: "yahoo", email: "", app_password: "", host: "", port: 993 });
  const oauth = useMutation({ mutationFn: (p: string) => api<{ url: string }>(`/oauth/${p}/start`), onSuccess: (r) => { window.location.href = r.url; } });
  const addImap = useMutation({
    mutationFn: () => api("/accounts/imap", { method: "POST", body: { ...imap, preset: imap.preset === "custom" ? null : imap.preset, host: imap.host || null } }),
    onSuccess: () => { setImap({ ...imap, email: "", app_password: "" }); qc.invalidateQueries(); },
  });
  const act = useMutation({
    mutationFn: ({ id, op }: { id: number; op: "sync" | "full" | "toggle" | "delete"; enabled?: boolean }) =>
      op === "delete" ? api(`/accounts/${id}`, { method: "DELETE" })
        : op === "toggle" ? api(`/accounts/${id}`, { method: "PATCH", body: { enabled: !accounts.data?.find((a) => a.id === id)?.enabled } })
        : api(`/accounts/${id}/sync`, { method: "POST", params: { full: op === "full" } }),
    onSuccess: () => qc.invalidateQueries(),
  });
  const p = status.data?.providers;
  return (
    <div className="space-y-5">
      {sp.get("connected") && <p className="flex items-center gap-1.5 text-sm text-good"><Icon name="check" />Connected {sp.get("connected")} — the first sync has started.</p>}
      {sp.get("error") && <p className="flex items-center gap-1.5 text-sm text-bad"><Icon name="alert" />{sp.get("error")}</p>}

      <Card title="Connected mailboxes">
        {!accounts.data?.length ? <p className="text-sm text-ink-2">No mailboxes yet.</p> : (
          <ul className="divide-y divide-line">
            {accounts.data.map((a) => (
              <li key={a.id} className="flex flex-wrap items-center gap-3 py-3">
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium">{a.email_address}</p>
                  <p className="text-xs text-ink-2">{a.provider === "outlook" ? "Outlook (Microsoft Graph)" : a.auth_type === "oauth" ? "Gmail (Google sign-in)" : `IMAP · app password`} · last sync {relTime(a.last_synced_at)}</p>
                  {a.last_error && <p className="mt-0.5 text-xs text-bad">{a.last_error}</p>}
                </div>
                <StatusPill status={a.enabled ? a.status : "skipped"} />
                <div className="flex gap-1">
                  <button className="btn-outline h-8 text-xs" onClick={() => act.mutate({ id: a.id, op: "sync" })}>Sync</button>
                  <button className="btn-ghost h-8 text-xs" title="Forget the sync position and re-scan the whole backfill window (nothing is duplicated)" onClick={() => act.mutate({ id: a.id, op: "full" })}>Full re-scan</button>
                  <button className="btn-ghost h-8 text-xs" onClick={() => act.mutate({ id: a.id, op: "toggle" })}>{a.enabled ? "Pause" : "Resume"}</button>
                  <button className="btn-ghost h-8 px-2 text-bad" aria-label="Remove mailbox" onClick={() => confirm(`Remove ${a.email_address}? Transactions already imported are kept.`) && act.mutate({ id: a.id, op: "delete" })}><Icon name="trash" /></button>
                </div>
              </li>
            ))}
          </ul>
        )}
        <ErrorNote error={act.error} />
      </Card>

      <div className="grid gap-5 lg:grid-cols-2">
        <Card title="Sign in with your provider (recommended)">
          <p className="mb-4 text-sm text-ink-2">Read-only access through OAuth. Your password never reaches this server, and you can revoke access any time from your Google or Microsoft account.</p>
          <div className="flex flex-wrap gap-2">
            <button className="btn-outline" disabled={!p?.gmail || oauth.isPending} onClick={() => oauth.mutate("gmail")}>Connect Gmail</button>
            <button className="btn-outline" disabled={!p?.outlook || oauth.isPending} onClick={() => oauth.mutate("outlook")}>Connect Outlook / Hotmail</button>
          </div>
          {(!p?.gmail || !p?.outlook) && <p className="mt-3 text-xs text-muted">A disabled button means the server admin hasn't added that provider's OAuth client ID yet (see README → “OAuth setup”).</p>}
          <ErrorNote error={oauth.error} />
        </Card>

        <Card title="Use an app password (Yahoo, Zoho, iCloud, any IMAP)">
          <form className="grid gap-3" onSubmit={(e) => { e.preventDefault(); addImap.mutate(); }}>
            <div>
              <label className="label" htmlFor="preset">Provider</label>
              <select id="preset" className="input" value={imap.preset} onChange={(e) => setImap({ ...imap, preset: e.target.value })}>
                {Object.keys(status.data?.imap_presets ?? {}).map((k) => <option key={k} value={k}>{k[0].toUpperCase() + k.slice(1)}</option>)}
                <option value="custom">Other IMAP server…</option>
              </select>
            </div>
            {imap.preset === "custom" && (
              <div className="grid grid-cols-[1fr_6rem] gap-2">
                <div><label className="label" htmlFor="host">IMAP host</label><input id="host" className="input" required value={imap.host} onChange={(e) => setImap({ ...imap, host: e.target.value })} /></div>
                <div><label className="label" htmlFor="port">Port</label><input id="port" className="input" type="number" value={imap.port} onChange={(e) => setImap({ ...imap, port: Number(e.target.value) })} /></div>
              </div>
            )}
            <div><label className="label" htmlFor="em">Email address</label><input id="em" className="input" type="email" required value={imap.email} onChange={(e) => setImap({ ...imap, email: e.target.value })} /></div>
            <div>
              <label className="label" htmlFor="ap">App password</label>
              <input id="ap" className="input" type="password" required autoComplete="off" value={imap.app_password} onChange={(e) => setImap({ ...imap, app_password: e.target.value })} />
              <p className="mt-1 text-xs text-muted">Create one in your mail account's security settings (2-step verification required). Not your normal password. Stored encrypted.</p>
            </div>
            <div className="flex items-center gap-3"><button className="btn-primary" disabled={addImap.isPending}>{addImap.isPending && <Spinner />}Test & connect</button><ErrorNote error={addImap.error} /></div>
          </form>
        </Card>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ categories & rules
function Categories() {
  const qc = useQueryClient();
  const { categories, catById } = useApp();
  const rules = useQuery({ queryKey: ["rules"], queryFn: () => api<Rule[]>("/rules") });
  const [newCat, setNewCat] = useState({ name: "", kind: "expense" });
  const [newRule, setNewRule] = useState({ field: "merchant", match_type: "contains", pattern: "", category_id: 0 });
  const [showSeed, setShowSeed] = useState(false);
  const inv = () => qc.invalidateQueries();
  const addCat = useMutation({ mutationFn: () => api<Category>("/categories", { method: "POST", body: newCat }), onSuccess: () => { setNewCat({ name: "", kind: "expense" }); inv(); } });
  const delCat = useMutation({ mutationFn: (id: number) => api(`/categories/${id}`, { method: "DELETE" }), onSuccess: inv });
  const addRule = useMutation({ mutationFn: () => api("/rules", { method: "POST", body: newRule }), onSuccess: () => { setNewRule({ ...newRule, pattern: "" }); inv(); } });
  const delRule = useMutation({ mutationFn: (id: number) => api(`/rules/${id}`, { method: "DELETE" }), onSuccess: inv });
  const recat = useMutation({ mutationFn: () => api<{ processed: number }>("/categories/recategorize", { method: "POST" }), onSuccess: inv });
  const visibleRules = (rules.data ?? []).filter((r) => showSeed || r.source !== "seed");

  return (
    <div className="grid gap-5 lg:grid-cols-2">
      <Card title="Categories">
        <form className="mb-4 flex gap-2" onSubmit={(e) => { e.preventDefault(); addCat.mutate(); }}>
          <input className="input" placeholder="New category" required value={newCat.name} onChange={(e) => setNewCat({ ...newCat, name: e.target.value })} />
          <select className="input w-32" value={newCat.kind} onChange={(e) => setNewCat({ ...newCat, kind: e.target.value })}>
            <option value="expense">Expense</option><option value="income">Income</option><option value="transfer">Transfer</option>
          </select>
          <button className="btn-primary"><Icon name="plus" />Add</button>
        </form>
        <ErrorNote error={addCat.error || delCat.error} />
        <ul className="divide-y divide-line">
          {categories.map((c) => (
            <li key={c.id} className="flex items-center justify-between gap-2 py-2 text-sm">
              <span>{c.name} {c.kind !== "expense" && <Badge>{c.kind}</Badge>}</span>
              <button className="btn-ghost h-7 px-2 text-muted hover:text-bad" aria-label={`Delete ${c.name}`} onClick={() => confirm(`Delete “${c.name}”? Its transactions become Unassigned.`) && delCat.mutate(c.id)}><Icon name="trash" /></button>
            </li>
          ))}
        </ul>
        <p className="mt-3 text-xs text-muted">Transfer categories (card bill payments, investments, self-transfers) are left out of spending totals.</p>
      </Card>

      <Card title="Rules" actions={<button className="btn-outline h-8 text-xs" onClick={() => recat.mutate()} disabled={recat.isPending}>{recat.isPending ? <Spinner className="h-3 w-3" /> : <Icon name="refresh" />}Re-apply to all</button>}>
        <p className="mb-3 text-sm text-ink-2">Rules run first. After them come your own past choices for the same merchant, then similar transactions, then the local AI. If none is confident, the transaction stays <em>Unassigned</em>.</p>
        <form className="mb-4 grid gap-2 sm:grid-cols-[7rem_7rem_1fr]" onSubmit={(e) => { e.preventDefault(); addRule.mutate(); }}>
          <select className="input" value={newRule.field} onChange={(e) => setNewRule({ ...newRule, field: e.target.value })} aria-label="Field">
            <option value="merchant">Merchant</option><option value="vpa">UPI ID</option><option value="description">Description</option><option value="sender">Sender</option><option value="any">Anything</option>
          </select>
          <select className="input" value={newRule.match_type} onChange={(e) => setNewRule({ ...newRule, match_type: e.target.value })} aria-label="Match">
            <option value="contains">contains</option><option value="equals">equals</option><option value="word">word</option><option value="regex">regex</option>
          </select>
          <input className="input" placeholder="e.g. SWIGGY" required value={newRule.pattern} onChange={(e) => setNewRule({ ...newRule, pattern: e.target.value })} />
          <select className="input sm:col-span-2" required value={newRule.category_id} onChange={(e) => setNewRule({ ...newRule, category_id: Number(e.target.value) })} aria-label="Category">
            <option value={0} disabled>→ Category</option>
            {categories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
          <button className="btn-primary" disabled={!newRule.category_id}><Icon name="plus" />Add rule</button>
        </form>
        <ErrorNote error={addRule.error} />
        {recat.data && <p className="mb-2 text-xs text-good">Re-applied to {recat.data.processed} transactions.</p>}
        <label className="mb-2 flex items-center gap-2 text-xs text-ink-2"><input type="checkbox" checked={showSeed} onChange={(e) => setShowSeed(e.target.checked)} />Show built-in starter rules ({rules.data?.filter((r) => r.source === "seed").length ?? 0})</label>
        <ul className="max-h-96 divide-y divide-line overflow-auto">
          {visibleRules.map((r) => (
            <li key={r.id} className="flex items-center justify-between gap-2 py-2 text-sm">
              <span className="min-w-0 truncate"><span className="text-ink-2">{r.field} {r.match_type}</span> “{r.pattern}” → <span className="font-medium">{catById.get(r.category_id)?.name}</span> {r.source === "override" && <Badge tone="accent">from your edit</Badge>}</span>
              <button className="btn-ghost h-7 px-2 text-muted hover:text-bad" aria-label="Delete rule" onClick={() => delRule.mutate(r.id)}><Icon name="trash" /></button>
            </li>
          ))}
          {!visibleRules.length && <li className="py-2 text-sm text-muted">No rules of your own yet. Tick “all” when changing a category to create one.</li>}
        </ul>
      </Card>
    </div>
  );
}

// ------------------------------------------------------------------ instruments
function Instruments() {
  const qc = useQueryClient();
  const list = useQuery({ queryKey: ["instruments"], queryFn: () => api<Instrument[]>("/instruments") });
  const patch = useMutation({ mutationFn: ({ id, body }: { id: number; body: Partial<Instrument> }) => api(`/instruments/${id}`, { method: "PATCH", body }), onSuccess: () => qc.invalidateQueries() });
  return (
    <Card title="Cards & accounts found in your mail">
      <p className="mb-3 text-sm text-ink-2">Discovered automatically. Give them nicknames, and mark which are yours: “Dear Customer” alerts for a card or account marked <em>yours</em> are counted as verified.</p>
      <ul className="divide-y divide-line">
        {list.data?.map((i) => (
          <li key={i.id} className="flex flex-wrap items-center gap-3 py-2.5">
            <span className="min-w-[14rem] flex-1 text-sm">{i.bank_name} · {INSTRUMENT_LABEL[i.instrument_type] ?? i.instrument_type} ••{i.last4} {i.card_network && <Badge>{i.card_network}</Badge>}</span>
            <input className="input h-8 w-48 text-[13px]" placeholder="Nickname" defaultValue={i.nickname ?? ""} onBlur={(e) => e.target.value !== (i.nickname ?? "") && patch.mutate({ id: i.id, body: { nickname: e.target.value } })} />
            <label className="flex items-center gap-1.5 text-xs text-ink-2"><input type="checkbox" checked={i.owner_verified} onChange={(e) => patch.mutate({ id: i.id, body: { owner_verified: e.target.checked } })} />Mine</label>
          </li>
        ))}
        {list.data?.length === 0 && <li className="py-3 text-sm text-muted">Nothing yet — cards and accounts appear after the first sync.</li>}
      </ul>
    </Card>
  );
}

// ------------------------------------------------------------------ preferences
type Field = { key: string; label: string; help?: string; type: "number" | "text" | "bool" | "select"; options?: [string, string][]; min?: number; max?: number };
const PREFS: { group: string; fields: Field[] }[] = [
  { group: "Sync", fields: [
    { key: "sync.interval_minutes", label: "Sync every (minutes)", type: "number", min: 5, max: 1440 },
    { key: "sync.lookback_days", label: "Re-check window (days)", help: "Every run re-lists this many days to catch late or missed emails.", type: "number", min: 0, max: 365 },
    { key: "sync.initial_backfill_days", label: "First sync goes back (days)", type: "number", min: 1, max: 3650 },
    { key: "sync.include_trash", label: "Also scan Trash / Deleted items", type: "bool" },
  ] },
  { group: "Ownership filter", fields: [
    { key: "ownership.enabled", label: "Only keep emails addressed to me", type: "bool" },
    { key: "ownership.when_no_name", label: "Emails that say “Dear Customer”", type: "select", options: [["accept", "Keep (marked unverified)"], ["review", "Send to Review"], ["reject", "Skip"]] },
  ] },
  { group: "Categorisation", fields: [
    { key: "categorization.history.enabled", label: "Learn from my past choices", type: "bool" },
    { key: "categorization.embeddings.enabled", label: "Match similar transactions", type: "bool" },
    { key: "categorization.llm.enabled", label: "Ask the local AI when unsure", type: "bool" },
  ] },
  { group: "Display", fields: [
    { key: "app.timezone", label: "Time zone", type: "text" },
    { key: "app.currency", label: "Currency", type: "text" },
    { key: "app.fiscal_year_start_month", label: "Financial year starts", type: "select", options: [["4", "April (India)"], ["1", "January"], ["7", "July"], ["10", "October"]] },
    { key: "ui.refresh_poll_seconds", label: "Fallback refresh (seconds)", help: "Used only when live updates are unavailable.", type: "number", min: 10, max: 3600 },
  ] },
];

function Preferences() {
  const qc = useQueryClient();
  const { settings } = useApp();
  const [vals, setVals] = useState<Record<string, unknown>>({});
  useEffect(() => { if (settings) setVals(settings.effective); }, [settings]);
  const save = useMutation({
    mutationFn: () => {
      const tree: Record<string, Record<string, unknown>> = {};
      for (const { fields } of PREFS) for (const f of fields) {
        const [a, ...rest] = f.key.split(".");
        let node = (tree[a] ??= {}) as Record<string, unknown>;
        rest.slice(0, -1).forEach((k) => { node = (node[k] ??= {}) as Record<string, unknown>; });
        let v = vals[f.key];
        if (f.type === "number" || f.key === "app.fiscal_year_start_month") v = Number(v);
        node[rest.at(-1)!] = v;
      }
      return api("/settings", { method: "PUT", body: tree });
    },
    onSuccess: () => qc.invalidateQueries(),
  });
  if (!settings) return <Spinner />;
  const input = (f: Field): ReactNode => {
    const v = vals[f.key];
    if (f.type === "bool") return <input type="checkbox" className="h-4 w-4" checked={Boolean(v)} onChange={(e) => setVals({ ...vals, [f.key]: e.target.checked })} />;
    if (f.type === "select") return <select className="input" value={String(v)} onChange={(e) => setVals({ ...vals, [f.key]: e.target.value })}>{f.options!.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>;
    return <input className="input" type={f.type} min={f.min} max={f.max} value={String(v ?? "")} onChange={(e) => setVals({ ...vals, [f.key]: e.target.value })} />;
  };
  const server = settings.server;
  return (
    <div className="grid gap-5 lg:grid-cols-[1fr_22rem]">
      <Card title="Your preferences">
        <div className="space-y-6">
          {PREFS.map((g) => (
            <fieldset key={g.group}>
              <legend className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted">{g.group}</legend>
              <div className="grid gap-3 sm:grid-cols-2">
                {g.fields.map((f) => (
                  <div key={f.key} className={f.type === "bool" ? "flex items-center gap-2 sm:col-span-2" : ""}>
                    {f.type === "bool" ? <>{input(f)}<span className="text-sm">{f.label}</span></> : <><label className="label">{f.label}</label>{input(f)}</>}
                    {f.help && <p className="mt-1 text-xs text-muted">{f.help}</p>}
                  </div>
                ))}
              </div>
            </fieldset>
          ))}
          <div className="flex items-center gap-3"><button className="btn-primary" onClick={() => save.mutate()} disabled={save.isPending}>Save preferences</button><Saved show={save.isSuccess} /><ErrorNote error={save.error} /></div>
        </div>
      </Card>
      <Card title="Server configuration">
        <p className="mb-3 text-xs text-ink-2">Set by the administrator in <code>config/settings.yaml</code> or <code>MAILLEDGER__…</code> environment variables. Secrets are never shown.</p>
        <dl className="space-y-1.5 text-xs">
          {["llm.model", "llm.base_url", "llm.enabled", "categorization.embeddings.model", "parsing.min_confidence", "parsing.dedupe_window_minutes", "sync.max_messages_per_run", "sync.retain_raw_email", "security.allow_registration"].map((k) => (
            <div key={k} className="grid grid-cols-[1fr_auto] gap-2"><dt className="truncate text-ink-2">{k}</dt><dd className="truncate text-right font-medium text-ink">{String(server[k])}</dd></div>
          ))}
        </dl>
      </Card>
    </div>
  );
}

// ------------------------------------------------------------------ security
function Security() {
  const { user } = useApp();
  const qc = useQueryClient();
  const [pw, setPw] = useState({ current_password: "", new_password: "" });
  const [setup, setSetup] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [code, setCode] = useState("");
  const changePw = useMutation({ mutationFn: () => api("/auth/password", { method: "POST", body: pw }), onSuccess: () => setPw({ current_password: "", new_password: "" }) });
  const start = useMutation({ mutationFn: () => api<{ secret: string; otpauth_uri: string }>("/auth/totp/setup", { method: "POST" }), onSuccess: setSetup });
  const enable = useMutation({ mutationFn: () => api("/auth/totp/enable", { method: "POST", body: { code } }), onSuccess: () => { setSetup(null); setCode(""); qc.invalidateQueries({ queryKey: ["me"] }); } });
  const disable = useMutation({ mutationFn: () => api("/auth/totp/disable", { method: "POST", body: { code } }), onSuccess: () => { setCode(""); qc.invalidateQueries({ queryKey: ["me"] }); } });
  return (
    <div className="grid gap-5 lg:grid-cols-2">
      <Card title="Password">
        <form className="grid max-w-sm gap-3" onSubmit={(e) => { e.preventDefault(); changePw.mutate(); }}>
          <div><label className="label" htmlFor="cp">Current password</label><input id="cp" className="input" type="password" autoComplete="current-password" value={pw.current_password} onChange={(e) => setPw({ ...pw, current_password: e.target.value })} /></div>
          <div><label className="label" htmlFor="np">New password</label><input id="np" className="input" type="password" minLength={10} autoComplete="new-password" value={pw.new_password} onChange={(e) => setPw({ ...pw, new_password: e.target.value })} /></div>
          <div className="flex items-center gap-3"><button className="btn-primary" disabled={changePw.isPending}>Change password</button><Saved show={changePw.isSuccess} /><ErrorNote error={changePw.error} /></div>
        </form>
      </Card>
      <Card title="Two-factor sign-in">
        {user.totp_enabled ? (
          <div className="grid max-w-sm gap-3">
            <p className="flex items-center gap-1.5 text-sm text-good"><Icon name="shield" />Enabled — an authenticator code is required at sign-in.</p>
            <input className="input tabular" placeholder="Current code to disable" value={code} onChange={(e) => setCode(e.target.value)} />
            <div><button className="btn-outline" onClick={() => disable.mutate()}>Disable</button></div>
            <ErrorNote error={disable.error} />
          </div>
        ) : setup ? (
          <div className="grid max-w-sm gap-3">
            <p className="text-sm text-ink-2">Add this key to your authenticator app (Aegis, Google Authenticator, 1Password…), then enter the 6-digit code.</p>
            <code className="break-all rounded-lg border border-line bg-raised p-2 text-sm">{setup.secret}</code>
            <a className="text-xs text-accent hover:underline" href={setup.otpauth_uri}>Open in authenticator app</a>
            <input className="input tabular" inputMode="numeric" placeholder="123456" value={code} onChange={(e) => setCode(e.target.value)} />
            <div><button className="btn-primary" onClick={() => enable.mutate()}>Turn on</button></div>
            <ErrorNote error={enable.error} />
          </div>
        ) : (
          <div className="grid max-w-sm gap-3">
            <p className="text-sm text-ink-2">Recommended if this server is reachable from the internet. It holds your financial history.</p>
            <div><button className="btn-primary" onClick={() => start.mutate()}>Set up authenticator</button></div>
          </div>
        )}
      </Card>
    </div>
  );
}
