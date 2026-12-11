import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { FilterBar } from "../components/FilterBar";
import { Badge, Drawer, Empty, ErrorNote, Icon, Segmented, Spinner } from "../components/ui";
import { useFilters } from "../hooks/useFilters";
import { api, qs, type Page, type Txn, type TxnDetail } from "../lib/api";
import { useApp } from "../lib/context";
import { dateOnly, instrumentText, money, txnWhen } from "../lib/format";

const sourcesText = (emails: number, statements: number) =>
  [emails ? `${emails} email${emails > 1 ? "s" : ""}` : null, statements ? `${statements} statement${statements > 1 ? "s" : ""}` : null]
    .filter(Boolean).join(" + ") || "—";

const SOURCE_LABEL: Record<string, string> = { rule: "Rule", history: "Your history", embedding: "Similar txns", llm: "AI", none: "" };

function CategoryCell({ t, onSaved }: { t: Txn; onSaved: () => void }) {
  const { categories } = useApp();
  const [applyAll, setApplyAll] = useState(false);
  const m = useMutation({
    mutationFn: (category_id: number) => api(`/transactions/${t.id}`, { method: "PATCH", body: { category_id, apply_to_merchant: applyAll } }),
    onSuccess: onSaved,
  });
  const source = t.user_category_id ? "You" : SOURCE_LABEL[t.auto_category_source];
  return (
    <div className="flex min-w-[11rem] flex-col gap-1">
      <select aria-label="Category" value={t.category_id ?? 0} disabled={m.isPending}
        onChange={(e) => m.mutate(Number(e.target.value))}
        className={`h-8 rounded-md border bg-raised px-2 text-[13px] focus:outline-none focus:ring-2 focus:ring-accent/40 ${t.is_unassigned ? "border-warn/60 text-warn" : "border-line text-ink"}`}>
        <option value={0}>{t.is_unassigned ? "Unassigned" : "↺ Automatic"}</option>
        {categories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
      </select>
      <div className="flex items-center gap-2 text-[11px] text-muted">
        {source && <span title={t.auto_confidence ? `confidence ${Math.round(t.auto_confidence * 100)}%` : undefined}>{source}</span>}
        {t.needs_llm_category && <span className="flex items-center gap-1"><Spinner className="h-2.5 w-2.5" />AI pending</span>}
        {t.merchant_normalized && (
          <label className="ml-auto flex cursor-pointer items-center gap-1" title={`Also apply to every ${t.merchant_normalized} transaction, now and in future`}>
            <input type="checkbox" className="h-3 w-3 accent-[rgb(var(--accent))]" checked={applyAll} onChange={(e) => setApplyAll(e.target.checked)} />all
          </label>
        )}
      </div>
    </div>
  );
}

function Detail({ id, onClose }: { id: number; onClose: () => void }) {
  const qc = useQueryClient();
  const { catById } = useApp();
  const d = useQuery({ queryKey: ["txn", id], queryFn: () => api<TxnDetail>(`/transactions/${id}`) });
  const [notes, setNotes] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) => api(`/transactions/${id}`, { method: "PATCH", body }),
    onSuccess: () => qc.invalidateQueries(),
  });
  const t = d.data;
  const row = (k: string, v: React.ReactNode) => v ? <div className="grid grid-cols-[8.5rem_1fr] gap-2 py-1.5 text-sm"><dt className="text-ink-2">{k}</dt><dd className="break-words text-ink">{v}</dd></div> : null;
  return (
    <Drawer open onClose={onClose} title={t ? (
      <div>
        <p className={`text-2xl font-semibold ${t.direction === "credit" ? "text-good" : "text-ink"}`}>{t.direction === "credit" ? "+" : "−"}{money(t.amount)}</p>
        <p className="truncate text-sm text-ink-2">{t.merchant_normalized ?? t.upi_vpa ?? "Unknown merchant"} · {txnWhen(t)}</p>
      </div>
    ) : "Transaction"}>
      {!t ? <Spinner /> : (
        <div className="space-y-6">
          <dl className="divide-y divide-line">
            {row("Category", t.category_id ? catById.get(t.category_id)?.name : <Badge tone="warn">Unassigned</Badge>)}
            {row("Paid with", instrumentText(t))}
            {row("Card network", t.card_network)}
            {row("UPI ID", t.upi_vpa)}
            {row("UPI app", t.upi_app)}
            {row("Reference no.", t.reference_no)}
            {row("Balance after", t.balance_after && money(t.balance_after))}
            {row("Ownership", t.origin === "statement" ? <Badge tone="good"><Icon name="check" className="h-3 w-3" />Your statement</Badge> : t.ownership_status === "verified" ? <Badge tone="good"><Icon name="check" className="h-3 w-3" />Addressed to you</Badge> : <Badge>Not verified by name</Badge>)}
            {row("Parsed by", `${t.parser_name} (${Math.round((t.parser_confidence ?? 0) * 100)}%)`)}
            {row("Reported by", sourcesText(t.sources.length, t.statement_sources.length))}
            {row("Time", !t.time_known && "Not in the statement - only the date is known")}
          </dl>
          <div>
            <label className="label" htmlFor="notes">Notes</label>
            <textarea id="notes" className="input h-20 py-2" value={notes ?? t.user_notes ?? ""} onChange={(e) => setNotes(e.target.value)} />
            <div className="mt-2 flex items-center gap-2">
              <button className="btn-outline h-8 text-xs" disabled={notes === null || save.isPending} onClick={() => save.mutate({ user_notes: notes })}>Save notes</button>
              <button className="btn-ghost h-8 text-xs" onClick={() => save.mutate({ excluded: !t.excluded })}>{t.excluded ? "Include in totals" : "Exclude from totals"}</button>
            </div>
          </div>
          {t.statement_sources.length > 0 && (
            <div>
              <h3 className="mb-2 text-sm font-semibold">Bank statement</h3>
              <ul className="space-y-2">
                {t.statement_sources.map((s) => (
                  <li key={`${s.import_id}-${s.txn_date}`} className="rounded-lg border border-line bg-raised px-3 py-2 text-sm">
                    <Link to={`/statements?id=${s.import_id}`} className="flex items-center gap-1.5 text-xs font-medium text-ink-2 hover:text-ink hover:underline">
                      <Icon name="file" className="h-3.5 w-3.5" />{s.file_name}{s.page ? ` · page ${s.page}` : ""}
                    </Link>
                    <p className="mt-1 break-all text-ink">{s.description}</p>
                    <p className="mt-0.5 text-xs text-ink-2 tabular">{dateOnly(s.txn_date)}{s.balance && ` · balance ${money(s.balance)}`}</p>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {t.email_from && <div>
            <h3 className="mb-2 text-sm font-semibold">Email</h3>
            <p className="text-xs text-ink-2">{t.email_from} · {t.email_received_at && txnWhen({ txn_datetime: t.email_received_at })}</p>
            <p className="mb-2 text-sm font-medium">{t.email_subject}</p>
            {t.email_description && <p className="mb-3 rounded-lg bg-accent/5 px-3 py-2 text-sm text-ink">{t.email_description}</p>}
            <pre className="max-h-80 overflow-auto whitespace-pre-wrap rounded-lg border border-line bg-raised p-3 font-sans text-[13px] text-ink-2">{t.email_body_text}</pre>
            {t.sources.length > 1 && (
              <ul className="mt-3 space-y-1 text-xs text-ink-2">
                {t.sources.map((s) => <li key={s.id}>• {s.from_address} — {s.subject} {s.folder && s.folder !== "INBOX" && <Badge>{s.folder}</Badge>}</li>)}
              </ul>
            )}
          </div>}
        </div>
      )}
    </Drawer>
  );
}

export function Transactions() {
  const { fyStart, categories } = useApp();
  const f = useFilters(fyStart);
  const qc = useQueryClient();
  const [page, setPage] = useState(1);
  const [sort, setSort] = useState<"date" | "amount">("date");
  const [open, setOpen] = useState<number | null>(null);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [bulkCat, setBulkCat] = useState(0);
  const filterKey = JSON.stringify(f.params);
  useEffect(() => setPage(1), [filterKey]);
  const params = { ...f.params, page, page_size: 50, sort };
  const q = useQuery({ queryKey: ["txns", params], queryFn: () => api<Page<Txn>>("/transactions", { params }), placeholderData: keepPreviousData });
  const bulk = useMutation({
    mutationFn: () => api("/transactions/bulk", { method: "POST", body: { ids: [...selected], category_id: bulkCat } }),
    onSuccess: () => { setSelected(new Set()); qc.invalidateQueries(); },
  });
  const refresh = () => qc.invalidateQueries();
  const data = q.data;
  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;
  const toggle = (id: number) => setSelected((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Transactions</h1>
          <p className="text-sm text-ink-2">{data ? `${data.total.toLocaleString("en-IN")} transactions` : "Loading…"} · change a category and it is remembered for that merchant.</p>
        </div>
        <div className="flex items-center gap-2">
          <Segmented size="sm" value={f.direction || "all"} onChange={(v) => f.update({ direction: v === "all" ? undefined : v })}
            options={[{ value: "all", label: "All" }, { value: "debit", label: "Spent" }, { value: "credit", label: "Received" }]} />
          <a className="btn-outline h-8 text-xs" href={`/api/transactions/export.csv${qs(f.params)}`}><Icon name="download" />CSV</a>
        </div>
      </div>
      <FilterBar f={f} showSearch />

      {selected.size > 0 && (
        <div className="card flex flex-wrap items-center gap-3 px-4 py-2.5 text-sm">
          <span className="font-medium">{selected.size} selected</span>
          <select className="input h-8 w-auto py-0 text-[13px]" value={bulkCat} onChange={(e) => setBulkCat(Number(e.target.value))} aria-label="Category for selected">
            <option value={0}>Choose category…</option>
            {categories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
          <button className="btn-primary h-8 text-xs" disabled={!bulkCat || bulk.isPending} onClick={() => bulk.mutate()}>Apply</button>
          <button className="btn-ghost h-8 text-xs" onClick={() => setSelected(new Set())}>Clear</button>
          <ErrorNote error={bulk.error} />
        </div>
      )}

      <div className="card overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="border-b border-line text-left text-xs text-ink-2">
              <tr>
                <th className="w-10 px-3 py-2.5"><input type="checkbox" aria-label="Select page" checked={!!data?.items.length && data.items.every((t) => selected.has(t.id))}
                  onChange={(e) => setSelected(e.target.checked ? new Set(data?.items.map((t) => t.id)) : new Set())} /></th>
                <th className="px-3 py-2.5 font-medium"><button onClick={() => setSort("date")} className={sort === "date" ? "text-ink" : ""}>Date</button></th>
                <th className="px-3 py-2.5 font-medium">Merchant & description</th>
                <th className="px-3 py-2.5 font-medium">Paid with</th>
                <th className="px-3 py-2.5 font-medium">Category</th>
                <th className="px-3 py-2.5 text-right font-medium"><button onClick={() => setSort("amount")} className={sort === "amount" ? "text-ink" : ""}>Amount</button></th>
              </tr>
            </thead>
            <tbody>
              {data?.items.map((t) => (
                <tr key={t.id} className={`border-b border-line/70 align-top last:border-0 hover:bg-ink/[0.02] ${t.excluded ? "opacity-50" : ""}`}>
                  <td className="px-3 py-3"><input type="checkbox" aria-label="Select" checked={selected.has(t.id)} onChange={() => toggle(t.id)} /></td>
                  <td className="whitespace-nowrap px-3 py-3 text-ink-2 tabular" title={t.time_known ? undefined : "From a statement - date only"}>{txnWhen(t)}</td>
                  <td className="max-w-md px-3 py-3">
                    <button className="text-left" onClick={() => setOpen(t.id)}>
                      <span className="font-medium text-ink hover:underline">{t.merchant_normalized ?? t.upi_vpa ?? "Unknown"}</span>
                      {t.is_reversal && <Badge tone="good">Refund</Badge>}
                      {t.origin === "statement" && <span className="ml-1.5"><Badge title="Added from a bank statement - no email alert was found for it">statement</Badge></span>}
                      {t.origin === "email" && t.statement_verified && <span className="ml-1.5 inline-flex align-middle text-good" title="Confirmed by a bank statement"><Icon name="check" className="h-3.5 w-3.5" /></span>}
                      {t.ownership_status !== "verified" && <span className="ml-1.5"><Badge title="The email didn't name you - kept because it reached your mailbox">unverified</Badge></span>}
                      <span className="mt-0.5 line-clamp-2 block text-xs text-ink-2">{t.email_description}</span>
                    </button>
                  </td>
                  <td className="whitespace-nowrap px-3 py-3 text-xs text-ink-2">{instrumentText(t)}{t.upi_vpa && <span className="block text-muted">{t.upi_vpa}</span>}</td>
                  <td className="px-3 py-2"><CategoryCell t={t} onSaved={refresh} /></td>
                  <td className={`whitespace-nowrap px-3 py-3 text-right font-medium tabular ${t.direction === "credit" ? "text-good" : "text-ink"}`}>
                    {t.direction === "credit" ? "+" : "−"}{money(t.amount)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {q.isLoading && <div className="flex justify-center py-10"><Spinner /></div>}
        {data && data.items.length === 0 && <Empty title="No transactions match">Try a wider date range or clear the filters.</Empty>}
        {data && pages > 1 && (
          <div className="flex items-center justify-between border-t border-line px-4 py-2.5 text-sm text-ink-2">
            <span>Page {page} of {pages}</span>
            <div className="flex gap-2">
              <button className="btn-outline h-8 text-xs" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
              <button className="btn-outline h-8 text-xs" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</button>
            </div>
          </div>
        )}
      </div>
      {open !== null && <Detail id={open} onClose={() => setOpen(null)} />}
    </div>
  );
}
