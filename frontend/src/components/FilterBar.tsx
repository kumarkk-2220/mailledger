import { useQuery } from "@tanstack/react-query";
import { api, type FilterOptions } from "../lib/api";
import { INSTRUMENT_LABEL } from "../lib/format";
import { RANGES, type RangeId, type useFilters } from "../hooks/useFilters";
import { Icon, MultiSelect } from "./ui";

type F = ReturnType<typeof useFilters>;

export function FilterBar({ f, showSearch = false }: { f: F; showSearch?: boolean }) {
  const opts = useQuery({ queryKey: ["filter-options"], queryFn: () => api<FilterOptions>("/analytics/filters") });
  const o = opts.data;
  return (
    <div className="flex flex-wrap items-center gap-2">
      <select className="input h-8 w-auto py-0 pr-8 text-[13px]" value={f.range} aria-label="Date range"
        onChange={(e) => f.update({ range: e.target.value as RangeId })}>
        {RANGES.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}
      </select>
      {f.range === "custom" && (
        <>
          <input type="date" className="input h-8 w-auto text-[13px]" value={f.from ?? ""} aria-label="From" onChange={(e) => f.update({ from: e.target.value })} />
          <span className="text-muted">–</span>
          <input type="date" className="input h-8 w-auto text-[13px]" value={f.to ?? ""} aria-label="To" onChange={(e) => f.update({ to: e.target.value })} />
        </>
      )}
      <MultiSelect label="Payment type" value={f.multi.instrument_type} onChange={(v) => f.update({ instrument_type: v })}
        options={(o?.instrument_types ?? []).map((t) => ({ value: t, label: INSTRUMENT_LABEL[t] ?? t }))} />
      <MultiSelect label="Bank" value={f.multi.bank} onChange={(v) => f.update({ bank: v })}
        options={(o?.banks ?? []).map((b) => ({ value: b, label: b }))} />
      <MultiSelect label="Card / account" value={f.multi.instrument_id} onChange={(v) => f.update({ instrument_id: v })}
        options={(o?.instruments ?? []).map((i) => ({ value: String(i.id), label: i.label }))} />
      <MultiSelect label="Category" value={f.multi.category_id} onChange={(v) => f.update({ category_id: v })}
        options={[{ value: "-1", label: "Unassigned" }, ...(o?.categories ?? []).map((c) => ({ value: String(c.id), label: c.name }))]} />
      {(o?.mail_accounts.length ?? 0) > 1 && (
        <MultiSelect label="Mailbox" value={f.multi.mail_account_id} onChange={(v) => f.update({ mail_account_id: v })}
          options={(o?.mail_accounts ?? []).map((a) => ({ value: String(a.id), label: a.label }))} />
      )}
      {showSearch && (
        <label className="relative ml-auto w-full sm:w-64">
          <Icon name="search" className="pointer-events-none absolute left-2.5 top-2 h-4 w-4 text-muted" />
          <input className="input h-8 pl-8 text-[13px]" placeholder="Search merchant, UPI id, notes…" defaultValue={f.q}
            onKeyDown={(e) => e.key === "Enter" && f.update({ q: (e.target as HTMLInputElement).value })}
            onBlur={(e) => f.update({ q: e.target.value })} />
        </label>
      )}
      {f.activeCount > 0 && (
        <button className="btn-ghost h-8 px-2 text-xs" onClick={() => f.update({ instrument_type: [], bank: [], category_id: [], mail_account_id: [], instrument_id: [], direction: undefined })}>
          Clear filters
        </button>
      )}
    </div>
  );
}
