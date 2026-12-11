import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Badge, Card, Empty, ErrorNote, Icon, Segmented, Spinner } from "../components/ui";
import {
  api, ApiError, type Instrument, type SettingsPayload, type StatementDetail, type StatementImport, type StatementRow,
} from "../lib/api";
import { INSTRUMENT_LABEL, dateOnly, money, relTime, txnWhen } from "../lib/format";

type Tone = "neutral" | "accent" | "good" | "warn" | "bad";
const STATUS: Record<StatementRow["status"], [Tone, string]> = {
  new: ["accent", "New"],
  matched: ["good", "Matches an email alert"],
  duplicate: ["neutral", "Already in MailLedger"],
};
const ACTION: Record<string, [Tone, string]> = {
  created: ["accent", "Added"],
  merged: ["good", "Linked to alert"],
  duplicate: ["neutral", "Already there"],
  skipped: ["neutral", "Skipped"],
};
const IMPORT_STATUS: Record<StatementImport["status"], [Tone, string]> = {
  preview: ["warn", "Waiting for review"],
  imported: ["good", "Imported"],
  undone: ["neutral", "Undone"],
};

const errCode = (e: unknown) => (e instanceof ApiError ? (e.detail as { code?: string } | null)?.code : undefined);

function toBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).split(",", 2)[1] ?? "");
    r.onerror = () => reject(r.error ?? new Error("Could not read the file"));
    r.readAsDataURL(file);
  });
}

const accountText = (s: StatementImport) =>
  [s.bank_name, s.statement_kind === "credit_card" ? "Credit card" : "Account", s.last4 ? `••${s.last4}` : null].filter(Boolean).join(" · ");
const periodText = (s: StatementImport) =>
  s.period_start && s.period_end ? `${dateOnly(s.period_start)} – ${dateOnly(s.period_end)}` : "—";

export function Statements() {
  const [params, setParams] = useSearchParams();
  const openId = Number(params.get("id")) || null;
  const qc = useQueryClient();
  const list = useQuery({ queryKey: ["statements"], queryFn: () => api<StatementImport[]>("/statements") });
  const open = (id: number | null) => setParams(id ? { id: String(id) } : {});

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Statements</h1>
        <p className="max-w-3xl text-sm text-ink-2">
          For accounts and cards that don’t send email alerts, import the monthly statement. Lines that MailLedger already
          has from an email alert are recognised and linked rather than added twice. Imports run only when you ask.
        </p>
      </div>
      <Upload onRead={(d) => { qc.setQueryData(["statement", d.id], d); qc.invalidateQueries({ queryKey: ["statements"] }); open(d.id); }} />
      {openId && <StatementView key={openId} id={openId} onClose={() => open(null)} />}
      <History items={list.data} loading={list.isLoading} error={list.error} activeId={openId} onOpen={open} />
    </div>
  );
}

// ------------------------------------------------------------------ upload
function Upload({ onRead }: { onRead: (d: StatementDetail) => void }) {
  const settings = useQuery({ queryKey: ["settings"], queryFn: () => api<SettingsPayload>("/settings") });
  const maxMb = Number(settings.data?.effective["statements.max_file_mb"] ?? 15);
  const [file, setFile] = useState<File | null>(null);
  const [password, setPassword] = useState("");
  const [drag, setDrag] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const pwRef = useRef<HTMLInputElement>(null);

  const read = useMutation({
    mutationFn: async () => {
      if (!file) throw new Error("Choose a file first");
      if (file.size > maxMb * 1024 * 1024) throw new Error(`The file is larger than ${maxMb} MB.`);
      return api<StatementDetail>("/statements/preview", {
        method: "POST", body: { file_name: file.name, content_base64: await toBase64(file), password: password || null },
      });
    },
    onSuccess: (d) => {
      setFile(null);
      setPassword("");
      if (fileRef.current) fileRef.current.value = "";
      onRead(d);
    },
    onError: (e) => {
      if (errCode(e) === "password_required" || errCode(e) === "wrong_password") setTimeout(() => pwRef.current?.focus(), 0);
    },
  });
  const pick = (f: File | undefined | null) => { if (f) { setFile(f); read.reset(); } };
  const needPw = errCode(read.error) === "password_required" || errCode(read.error) === "wrong_password";

  return (
    <Card title="Import a statement">
      <form className="grid gap-4 lg:grid-cols-[1fr_20rem]" onSubmit={(e) => { e.preventDefault(); read.mutate(); }}>
        <label
          onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
          onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); pick(e.dataTransfer.files[0]); }}
          className={`flex min-h-[9rem] cursor-pointer flex-col items-center justify-center gap-1.5 rounded-xl border-2 border-dashed px-4 py-6 text-center transition-colors ${drag ? "border-accent bg-accent/5" : "border-line hover:border-ink/25"}`}>
          <Icon name={file ? "file" : "upload"} className="mb-1 h-6 w-6 text-ink-2" />
          {file ? (
            <>
              <span className="max-w-full truncate text-sm font-medium">{file.name}</span>
              <span className="text-xs text-ink-2">{Math.max(1, Math.round(file.size / 1024)).toLocaleString("en-IN")} KB · click to choose another</span>
            </>
          ) : (
            <>
              <span className="text-sm font-medium">Drop a statement here, or click to choose</span>
              <span className="text-xs text-ink-2">PDF, CSV, XLS or XLSX · up to {maxMb} MB</span>
            </>
          )}
          <input ref={fileRef} type="file" className="sr-only" accept=".pdf,.csv,.xls,.xlsx,.txt,application/pdf"
            onChange={(e) => pick(e.target.files?.[0])} />
        </label>

        <div className="flex flex-col gap-3">
          <div>
            <label className="label" htmlFor="stmt-pw">File password <span className="font-normal text-muted">· only if the file is locked</span></label>
            <input id="stmt-pw" ref={pwRef} type="password" autoComplete="off" spellCheck={false}
              className={`input ${needPw ? "border-warn ring-2 ring-warn/30" : ""}`} value={password}
              onChange={(e) => setPassword(e.target.value)} placeholder="As given by your bank" />
            <p className="mt-1.5 flex items-start gap-1.5 text-xs text-ink-2">
              <Icon name="lock" className="mt-px h-3.5 w-3.5 shrink-0" />
              Used once to open the file. Neither the password nor the file is stored.
            </p>
          </div>
          <button type="submit" className="btn-primary" disabled={!file || read.isPending}>
            {read.isPending ? <><Spinner />Reading…</> : <><Icon name="file" />Read statement</>}
          </button>
          <ErrorNote error={read.error} />
        </div>
      </form>
    </Card>
  );
}

// ------------------------------------------------------------------ one statement: review, import, undo
function StatementView({ id, onClose }: { id: number; onClose: () => void }) {
  const qc = useQueryClient();
  const d = useQuery({ queryKey: ["statement", id], queryFn: () => api<StatementDetail>(`/statements/${id}`) });
  const [excluded, setExcluded] = useState<Set<number>>(new Set());
  const [filter, setFilter] = useState<"all" | "new" | "matched" | "duplicate" | "flagged">("all");
  const [confirmUndo, setConfirmUndo] = useState(false);

  const done = (data: StatementDetail) => {
    qc.setQueryData(["statement", id], data);
    qc.invalidateQueries({ predicate: (q) => !["statement", "me"].includes(String(q.queryKey[0])) });
  };
  const commit = useMutation({
    mutationFn: () => api<StatementDetail>(`/statements/${id}/commit`, { method: "POST", body: { exclude_row_ids: [...excluded] } }),
    onSuccess: done,
  });
  const undo = useMutation({
    mutationFn: () => api<StatementDetail>(`/statements/${id}/undo`, { method: "POST" }),
    onSuccess: (data) => { setConfirmUndo(false); done(data); },
  });
  const discard = useMutation({
    mutationFn: () => api(`/statements/${id}`, { method: "DELETE" }),
    onSuccess: () => { qc.removeQueries({ queryKey: ["statement", id] }); qc.invalidateQueries({ queryKey: ["statements"] }); onClose(); },
  });

  if (d.isLoading) return <Card><Spinner /></Card>;
  const s = d.data;
  if (!s) return <Card><ErrorNote error={d.error ?? new Error("Statement not found")} /></Card>;

  const preview = s.status === "preview";
  const flagged = s.rows.filter((r) => r.issues.length).length;
  const count = (st: StatementRow["status"]) => s.rows.filter((r) => r.status === st).length;
  const shown = s.rows.filter((r) => filter === "all" || (filter === "flagged" ? r.issues.length > 0 : r.status === filter));
  const included = s.rows.filter((r) => !excluded.has(r.id));
  const willAdd = included.filter((r) => r.status === "new").length;
  const willLink = included.filter((r) => r.status === "matched").length;
  const toggle = (rid: number) => setExcluded((x) => { const n = new Set(x); n.has(rid) ? n.delete(rid) : n.add(rid); return n; });
  const selectable = s.rows.filter((r) => r.status !== "duplicate");
  const [tone, label] = IMPORT_STATUS[s.status];

  return (
    <Card
      title={<span className="flex min-w-0 items-center gap-2"><Icon name="file" className="h-4 w-4 shrink-0 text-ink-2" /><span className="truncate">{s.file_name}</span></span>}
      actions={<>
        <Badge tone={tone}>{label}</Badge>
        <button className="btn-ghost h-8 px-2" onClick={onClose} aria-label="Close statement"><Icon name="x" /></button>
      </>}>
      <div className="space-y-5">
        <dl className="grid grid-cols-2 gap-x-6 gap-y-3 text-sm sm:grid-cols-3 lg:grid-cols-6">
          <Fact k={s.statement_kind === "credit_card" ? "Credit card" : "Bank account"} v={`${s.bank_name ?? "Bank not detected"}${s.last4 ? ` ••${s.last4}` : ""}`} />
          <Fact k="Period" v={periodText(s)} />
          <Fact k="Lines read" v={`${s.rows.length}${s.page_count && s.file_type === "pdf" ? ` from ${s.page_count} page${s.page_count > 1 ? "s" : ""}` : ""}`} />
          <Fact k="Money out / in" v={<span className="tabular">{money(s.counts.debits ?? 0)} / <span className="text-good">{money(s.counts.credits ?? 0)}</span></span>} />
          <Fact k="Name on statement" v={s.holder_name ? (
            <span className="flex flex-wrap items-center gap-1.5">{s.holder_name}
              {s.holder_matches === true && <Badge tone="good"><Icon name="check" className="h-3 w-3" />You</Badge>}
              {s.holder_matches === false && <Badge tone="warn"><Icon name="alert" className="h-3 w-3" />Not your name</Badge>}
            </span>) : "Not found"} />
          <Fact k="Running balance" v={s.balance_checked ? (
            <Badge tone={s.balance_ok === s.balance_checked ? "good" : "warn"}>
              <Icon name={s.balance_ok === s.balance_checked ? "check" : "alert"} className="h-3 w-3" />
              {s.balance_ok}/{s.balance_checked} rows add up
            </Badge>) : <span className="text-ink-2">Not in this file</span>} />
        </dl>

        {s.warnings.length > 0 && (
          <ul className="space-y-1 rounded-lg border border-warn/30 bg-warn/10 px-3 py-2 text-sm text-ink">
            {s.warnings.map((w) => <li key={w} className="flex items-start gap-2"><Icon name="alert" className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warn" />{w}</li>)}
          </ul>
        )}

        {preview && <ContextEditor key={`${s.statement_kind}-${s.bank_name}-${s.last4}-${s.instrument_id}`} s={s} onSaved={(x) => { qc.setQueryData<StatementDetail>(["statement", id], x); }} />}

        <div className="flex flex-wrap items-center justify-between gap-2">
          <Segmented size="sm" value={filter} onChange={setFilter} options={[
            { value: "all", label: `All ${s.rows.length}` },
            { value: "new", label: `New ${count("new")}` },
            { value: "matched", label: `Matches alerts ${count("matched")}` },
            { value: "duplicate", label: `Already in ${count("duplicate")}` },
            ...(flagged ? [{ value: "flagged" as const, label: `Needs a look ${flagged}` }] : []),
          ]} />
          {preview && selectable.length > 0 && (
            <button className="btn-ghost h-8 text-xs" onClick={() => setExcluded(excluded.size ? new Set() : new Set(selectable.map((r) => r.id)))}>
              {excluded.size ? "Select all" : "Select none"}
            </button>
          )}
        </div>

        <div className="-mx-5 overflow-x-auto border-y border-line">
          <table className="w-full text-sm">
            <thead className="text-left text-xs text-ink-2">
              <tr className="border-b border-line">
                {preview && <th className="w-10 py-2 pl-5 pr-2"><span className="sr-only">Include</span></th>}
                <th className={`hidden py-2 pr-3 font-medium sm:table-cell ${preview ? "" : "pl-5"}`}>Date</th>
                <th className={`py-2 pr-3 font-medium ${preview ? "" : "pl-5 sm:pl-0"}`}>Description</th>
                <th className="hidden py-2 pr-3 font-medium md:table-cell">{preview ? "What will happen" : "Result"}</th>
                <th className="py-2 pr-5 text-right font-medium sm:pr-3">Amount</th>
                <th className="hidden py-2 pr-5 text-right font-medium sm:table-cell">Balance</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((r) => <RowView key={r.id} r={r} preview={preview} included={!excluded.has(r.id)} onToggle={() => toggle(r.id)} />)}
              {!shown.length && <tr><td colSpan={6} className="px-5 py-8 text-center text-sm text-ink-2">Nothing in this view.</td></tr>}
            </tbody>
          </table>
        </div>

        {preview ? (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-sm text-ink-2">
              Importing adds <b className="text-ink">{willAdd}</b> new transaction{willAdd === 1 ? "" : "s"} and links{" "}
              <b className="text-ink">{willLink}</b> to email alerts already in MailLedger.
              {count("duplicate") > 0 && <> {count("duplicate")} already imported line{count("duplicate") === 1 ? " is" : "s are"} left as they are.</>}
            </p>
            <div className="flex items-center gap-2">
              <button className="btn-ghost" disabled={discard.isPending} onClick={() => discard.mutate()}>Discard</button>
              <button className="btn-primary" disabled={commit.isPending || willAdd + willLink === 0} onClick={() => commit.mutate()}>
                {commit.isPending ? <Spinner /> : <Icon name="check" />}Import {willAdd + willLink} line{willAdd + willLink === 1 ? "" : "s"}
              </button>
            </div>
          </div>
        ) : (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-sm text-ink-2">
              {s.status === "imported" ? <>Imported {relTime(s.imported_at)}: </> : <>Undone {relTime(s.undone_at)}. It had </>}
              <b className="text-ink">{s.counts.created ?? 0}</b> added, <b className="text-ink">{s.counts.merged ?? 0}</b> linked to alerts,{" "}
              {s.counts.duplicate ?? 0} already there, {s.counts.skipped ?? 0} skipped.
            </p>
            <div className="flex flex-wrap items-center gap-2">
              {s.status === "imported" && s.period_start && s.period_end && (
                <Link className="btn-outline h-8 text-xs" to={`/transactions?range=custom&from=${s.period_start}&to=${s.period_end}`}>View transactions</Link>
              )}
              {s.status === "imported" && (confirmUndo ? (
                <>
                  <span className="text-xs text-ink-2">Remove the {s.counts.created ?? 0} added rows and unlink the rest?</span>
                  <button className="btn-outline h-8 border-bad/40 text-xs text-bad" disabled={undo.isPending} onClick={() => undo.mutate()}>Yes, undo</button>
                  <button className="btn-ghost h-8 text-xs" onClick={() => setConfirmUndo(false)}>Keep</button>
                </>
              ) : (
                <button className="btn-ghost h-8 text-xs" onClick={() => setConfirmUndo(true)}><Icon name="undo" />Undo import</button>
              ))}
              {s.status === "undone" && <button className="btn-ghost h-8 text-xs" onClick={() => discard.mutate()}><Icon name="trash" />Delete record</button>}
            </div>
          </div>
        )}
        <ErrorNote error={commit.error ?? undo.error ?? discard.error} />
      </div>
    </Card>
  );
}

function Fact({ k, v }: { k: string; v: ReactNode }) {
  return <div className="min-w-0"><dt className="text-xs text-ink-2">{k}</dt><dd className="mt-0.5 break-words font-medium text-ink">{v}</dd></div>;
}

function RowView({ r, preview, included, onToggle }: { r: StatementRow; preview: boolean; included: boolean; onToggle: () => void }) {
  const [tone, label] = preview ? STATUS[r.status] : ACTION[r.action ?? "skipped"] ?? ["neutral", r.action ?? "—"];
  const dim = preview && (!included || r.status === "duplicate");
  return (
    <tr className={`border-b border-line/70 align-top last:border-0 ${dim ? "text-ink-2 opacity-60" : ""}`}>
      {preview && (
        <td className="py-2.5 pl-5 pr-2">
          {r.status !== "duplicate" && <input type="checkbox" checked={included} onChange={onToggle} aria-label={`Include ${r.description}`} />}
        </td>
      )}
      <td className={`hidden whitespace-nowrap py-2.5 pr-3 text-ink-2 tabular sm:table-cell ${preview ? "" : "pl-5"}`}>{dateOnly(r.txn_date)}</td>
      <td className={`max-w-md py-2.5 pr-3 sm:min-w-[11rem] ${preview ? "" : "pl-5 sm:pl-0"}`}>
        <span className="mb-0.5 block text-xs text-ink-2 tabular sm:hidden">{dateOnly(r.txn_date)}</span>
        <span className="font-medium text-ink">{r.merchant_raw ?? r.upi_vpa ?? "—"}</span>
        <span className="ml-1.5 text-xs text-muted">{INSTRUMENT_LABEL[r.instrument_type] ?? r.instrument_type}</span>
        <span className="mt-0.5 line-clamp-2 block text-xs [overflow-wrap:anywhere] text-ink-2" title={r.description}>{r.description}</span>
        {r.issues.map((i) => <span key={i} className="mt-1 flex items-start gap-1 text-xs text-warn"><Icon name="alert" className="mt-px h-3 w-3 shrink-0" />{i}</span>)}
        <span className="mt-1.5 block md:hidden"><Badge tone={tone}>{label}</Badge></span>
      </td>
      <td className="hidden min-w-[11rem] py-2.5 pr-3 md:table-cell">
        <Badge tone={tone}>{label}</Badge>
        {r.match && r.status === "matched" && (
          <span className="mt-1 block text-xs text-ink-2">
            {r.match_reason}. Alert {r.match.email_from ? `from ${r.match.email_from.split("@")[1] ?? r.match.email_from}` : ""} · {txnWhen(r.match)}
          </span>
        )}
      </td>
      <td className={`whitespace-nowrap py-2.5 pr-5 text-right font-medium tabular sm:pr-3 ${r.direction === "credit" ? "text-good" : "text-ink"}`}>
        {r.direction === "credit" ? "+" : "−"}{money(r.amount)}
      </td>
      <td className="hidden whitespace-nowrap py-2.5 pr-5 text-right text-ink-2 tabular sm:table-cell">{r.balance != null ? money(r.balance) : "—"}</td>
    </tr>
  );
}

function ContextEditor({ s, onSaved }: { s: StatementDetail; onSaved: (d: StatementDetail) => void }) {
  const instruments = useQuery({ queryKey: ["instruments"], queryFn: () => api<Instrument[]>("/instruments") });
  const [kind, setKind] = useState(s.statement_kind);
  const [bank, setBank] = useState(s.bank_name ?? "");
  const [last4, setLast4] = useState(s.last4 ?? "");
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) => api<StatementDetail>(`/statements/${s.id}`, { method: "PATCH", body }),
    onSuccess: onSaved,
  });
  const dirty = kind !== s.statement_kind || bank !== (s.bank_name ?? "") || last4 !== (s.last4 ?? "");
  const validLast4 = last4 === "" || /^\d{4}$/.test(last4);
  const saved = instruments.data?.filter((i) => i.instrument_type === "CREDIT_CARD" || i.instrument_type === "BANK_ACCOUNT") ?? [];

  return (
    <div className="rounded-lg border border-line bg-raised/60 px-4 py-3">
      <p className="mb-2.5 text-xs text-ink-2">Check which account or card this statement belongs to. Matching against your email alerts uses it.</p>
      <div className="flex flex-wrap items-end gap-3">
        <div>
          <span className="label">Statement of</span>
          <Segmented size="sm" value={kind} onChange={setKind}
            options={[{ value: "account", label: "Bank account" }, { value: "credit_card", label: "Credit card" }]} />
        </div>
        <div className="w-44">
          <label className="label" htmlFor="st-bank">Bank</label>
          <input id="st-bank" className="input h-8" value={bank} onChange={(e) => setBank(e.target.value)} placeholder="e.g. HDFC Bank" />
        </div>
        <div className="w-28">
          <label className="label" htmlFor="st-last4">Last 4 digits</label>
          <input id="st-last4" className={`input h-8 tabular ${validLast4 ? "" : "border-bad"}`} inputMode="numeric" maxLength={4}
            value={last4} onChange={(e) => setLast4(e.target.value.replace(/\D/g, ""))} placeholder="1234" />
        </div>
        <button className="btn-outline h-8 text-xs" disabled={!dirty || !validLast4 || save.isPending}
          onClick={() => save.mutate({ statement_kind: kind, bank_name: bank, last4 })}>
          {save.isPending ? <Spinner className="h-3.5 w-3.5" /> : <Icon name="refresh" />}Re-check matches
        </button>
        {saved.length > 0 && (
          <div className="w-60">
            <label className="label" htmlFor="st-inst">Or pick a saved one</label>
            <select id="st-inst" className="input h-8 py-0 text-[13px]" value={s.instrument_id ?? ""}
              onChange={(e) => e.target.value && save.mutate({ instrument_id: Number(e.target.value) })}>
              <option value="">Choose…</option>
              {saved.map((i) => (
                <option key={i.id} value={i.id}>
                  {i.nickname ? `${i.nickname} · ` : ""}{i.bank_name} · {INSTRUMENT_LABEL[i.instrument_type] ?? i.instrument_type}{i.last4 ? ` ••${i.last4}` : ""}
                </option>
              ))}
            </select>
          </div>
        )}
      </div>
      <ErrorNote error={save.error} />
    </div>
  );
}

// ------------------------------------------------------------------ history
function History({ items, loading, error, activeId, onOpen }: {
  items?: StatementImport[]; loading: boolean; error: unknown; activeId: number | null; onOpen: (id: number) => void;
}) {
  return (
    <Card title="Imported statements">
      {loading ? <Spinner /> : error ? <ErrorNote error={error} /> : !items?.length ? (
        <Empty title="No statements yet">Import a PDF, CSV or Excel statement above. It is checked against your email alerts before anything is saved.</Empty>
      ) : (
        <div className="-mx-5 overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-left text-xs text-ink-2">
              <tr className="border-b border-line">
                <th className="py-2 pl-5 pr-3 font-medium">File</th>
                <th className="py-2 pr-3 font-medium">For</th>
                <th className="py-2 pr-3 font-medium">Period</th>
                <th className="py-2 pr-3 font-medium">Result</th>
                <th className="py-2 pr-5 font-medium">Status</th>
              </tr>
            </thead>
            <tbody>
              {items.map((s) => {
                const [tone, label] = IMPORT_STATUS[s.status];
                return (
                  <tr key={s.id} className={`border-b border-line/70 last:border-0 ${activeId === s.id ? "bg-accent/5" : "hover:bg-ink/[0.02]"}`}>
                    <td className="max-w-[16rem] py-2.5 pl-5 pr-3">
                      <button className="flex max-w-full items-center gap-1.5 text-left font-medium text-ink hover:underline" onClick={() => onOpen(s.id)}>
                        {s.was_encrypted && <Icon name="lock" className="h-3.5 w-3.5 shrink-0 text-ink-2" />}
                        <span className="truncate">{s.file_name}</span>
                      </button>
                      <span className="text-xs text-ink-2">{relTime(s.imported_at ?? s.created_at)}</span>
                    </td>
                    <td className="whitespace-nowrap py-2.5 pr-3 text-ink-2">{accountText(s)}</td>
                    <td className="whitespace-nowrap py-2.5 pr-3 text-ink-2 tabular">{periodText(s)}</td>
                    <td className="whitespace-nowrap py-2.5 pr-3 text-xs text-ink-2">
                      {s.status === "preview"
                        ? `${s.counts.new ?? 0} new · ${s.counts.matched ?? 0} match alerts · ${s.counts.duplicate ?? 0} already in`
                        : `${s.counts.created ?? 0} added · ${s.counts.merged ?? 0} linked · ${s.counts.duplicate ?? 0} already there`}
                    </td>
                    <td className="py-2.5 pr-5"><Badge tone={tone}>{label}</Badge></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
