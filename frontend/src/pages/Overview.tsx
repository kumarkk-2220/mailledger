import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { BarList, INSTRUMENT_SLOT, OTHER, SLOTS, SegmentedBar, StackedColumns, StatTile } from "../components/charts";
import { FilterBar } from "../components/FilterBar";
import { Card, Empty, Segmented, Spinner } from "../components/ui";
import { useFilters, type Granularity } from "../hooks/useFilters";
import { api, type Account, type BreakdownRow, type Series, type Summary } from "../lib/api";
import { useApp } from "../lib/context";
import { INSTRUMENT_LABEL, money, moneyCompact, moneyWhole } from "../lib/format";

type GroupBy = "none" | "category" | "instrument_type";

export function Overview() {
  const { fyStart } = useApp();
  const f = useFilters(fyStart);
  const nav = useNavigate();
  const [groupBy, setGroupBy] = useState<GroupBy>("category");
  const p = f.params;

  const accounts = useQuery({ queryKey: ["accounts"], queryFn: () => api<Account[]>("/accounts") });
  const summary = useQuery({ queryKey: ["summary", p], queryFn: () => api<Summary>("/analytics/summary", { params: p }) });
  const series = useQuery({
    queryKey: ["timeseries", p, f.granularity, groupBy],
    queryFn: () => api<Series>("/analytics/timeseries", { params: { ...p, granularity: f.granularity, group_by: groupBy } }),
  });
  const byCategory = useQuery({ queryKey: ["bd-category", p], queryFn: () => api<BreakdownRow[]>("/analytics/breakdown", { params: { ...p, by: "category", limit: 10 } }) });
  const byMerchant = useQuery({ queryKey: ["bd-merchant", p], queryFn: () => api<BreakdownRow[]>("/analytics/breakdown", { params: { ...p, by: "merchant", limit: 8 } }) });
  const byType = useQuery({ queryKey: ["bd-type", p], queryFn: () => api<BreakdownRow[]>("/analytics/breakdown", { params: { ...p, by: "instrument_type" } }) });
  const byInstrument = useQuery({ queryKey: ["bd-inst", p], queryFn: () => api<BreakdownRow[]>("/analytics/breakdown", { params: { ...p, by: "instrument", limit: 8 } }) });
  // Stable colour per category: slots follow all-time spend order, so filters never repaint a category.
  const stable = useQuery({ queryKey: ["bd-category-alltime"], queryFn: () => api<BreakdownRow[]>("/analytics/breakdown", { params: { by: "category", limit: 7 } }) });

  const catColor = useMemo(() => {
    const m = new Map<string, string>();
    (stable.data ?? []).filter((r) => r.label !== "Unassigned").forEach((r, i) => m.set(r.label, SLOTS[i] ?? OTHER));
    return m;
  }, [stable.data]);

  const { keys, colorOf, folded } = useMemo(() => {
    const s = series.data;
    if (!s) return { keys: [] as string[], colorOf: () => SLOTS[0], folded: undefined as Series | undefined };
    if (groupBy === "none") return { keys: ["Total"], colorOf: () => SLOTS[0], folded: s };
    if (groupBy === "instrument_type") {
      return { keys: s.keys.map((k) => INSTRUMENT_LABEL[k] ?? k), colorOf: (k: string) => INSTRUMENT_SLOT[Object.keys(INSTRUMENT_LABEL).find((x) => INSTRUMENT_LABEL[x] === k) ?? "OTHER"] ?? OTHER,
        folded: { ...s, periods: s.periods.map((pp) => ({ ...pp, values: Object.fromEntries(Object.entries(pp.values).map(([k, v]) => [INSTRUMENT_LABEL[k] ?? k, v])) })) } };
    }
    // categories: those with a stable slot keep it; everything else folds into "Other" (never a generated hue)
    const named = s.keys.filter((k) => catColor.has(k));
    const rest = s.keys.filter((k) => !catColor.has(k));
    const periods = s.periods.map((pp) => {
      const values: Record<string, number> = {};
      for (const [k, v] of Object.entries(pp.values)) {
        const key = catColor.has(k) ? k : "Other";
        values[key] = (values[key] ?? 0) + v;
      }
      return { ...pp, values };
    });
    const order = [...named].sort((a, b) => SLOTS.indexOf(catColor.get(a)!) - SLOTS.indexOf(catColor.get(b)!));
    return { keys: rest.length ? [...order, "Other"] : order, colorOf: (k: string) => catColor.get(k) ?? OTHER, folded: { ...s, periods } };
  }, [series.data, groupBy, catColor]);

  const toTxns = (extra: Record<string, string>) => {
    const sp = new URLSearchParams(window.location.search);
    Object.entries(extra).forEach(([k, v]) => { sp.delete(k); sp.append(k, v); });
    nav(`/transactions?${sp.toString()}`);
  };

  if (accounts.data && accounts.data.length === 0) {
    return (
      <div className="card mx-auto max-w-lg">
        <Empty title="Connect a mailbox to get started">
          MailLedger reads the transaction alerts your bank, card and UPI apps send you. Connect Gmail or Outlook with
          read-only sign-in, or Yahoo and others with an app password.
          <div className="mt-4"><Link to="/settings?tab=mailboxes" className="btn-primary">Connect a mailbox</Link></div>
        </Empty>
      </div>
    );
  }

  const s = summary.data;
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Overview</h1>
          <p className="text-sm text-ink-2">Spending excludes transfers such as credit card bill payments and investments.</p>
        </div>
      </div>
      <FilterBar f={f} />

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        <StatTile hero label="Spent" value={s ? moneyWhole(s.spent) : "—"} hint={s ? `${s.count} transactions` : undefined} />
        <StatTile label="Received" value={s ? moneyCompact(s.received) : "—"} />
        <StatTile label="Net" value={s ? moneyCompact(s.net) : "—"} hint={s ? (s.net >= 0 ? "more in than out" : "more out than in") : undefined} tone={s ? (s.net >= 0 ? "good" : "bad") : undefined} />
        <div className="card px-5 py-4">
          <p className="text-[13px] text-ink-2">Unassigned</p>
          <p className="mt-1 text-2xl font-semibold text-ink">{s?.unassigned ?? "—"}</p>
          {!!s?.unassigned && <button onClick={() => toTxns({ category_id: "-1" })} className="mt-1 text-left text-xs font-medium text-accent hover:underline">Categorise now →</button>}
        </div>
      </div>

      <Card title="Spending over time" actions={
        <>
          <Segmented size="sm" value={groupBy} onChange={setGroupBy} options={[{ value: "category", label: "By category" }, { value: "instrument_type", label: "By payment type" }, { value: "none", label: "Total" }]} />
          <Segmented size="sm" value={f.granularity} onChange={(g: Granularity) => f.update({ g })} options={[{ value: "week", label: "Week" }, { value: "month", label: "Month" }, { value: "quarter", label: "Quarter" }, { value: "year", label: "Year" }]} />
        </>
      }>
        {series.isLoading || !folded ? <div className="flex h-72 items-center justify-center text-muted"><Spinner /></div>
          : folded.periods.length === 0 ? <Empty title="No spending in this range" />
          : <StackedColumns series={folded} keys={keys} colorOf={colorOf} />}
      </Card>

      <div className="grid gap-5 lg:grid-cols-3">
        <Card title="Where it went" className="lg:col-span-1">
          <BarList rows={byCategory.data ?? []} onPick={(r) => toTxns({ category_id: String(r.key) })} />
        </Card>
        <Card title="Top merchants">
          <BarList rows={byMerchant.data ?? []} onPick={(r) => toTxns({ q: r.label })} />
        </Card>
        <div className="space-y-5">
          <Card title="How you paid">
            <SegmentedBar rows={byType.data ?? []} colorOf={(k) => INSTRUMENT_SLOT[k] ?? OTHER} labelOf={(k) => INSTRUMENT_LABEL[k] ?? k} />
          </Card>
          <Card title="By card / account">
            <ul className="space-y-2">
              {(byInstrument.data ?? []).map((r) => (
                <li key={String(r.key)} className="flex items-center justify-between gap-3 text-sm">
                  <span className="truncate text-ink-2" title={r.label}>{r.label}</span>
                  <span className="tabular text-ink" title={money(r.amount)}>{moneyCompact(r.amount)}</span>
                </li>
              ))}
              {byInstrument.data?.length === 0 && <li className="text-sm text-muted">No data</li>}
            </ul>
          </Card>
        </div>
      </div>
      <p className="text-xs text-muted">Figures update automatically when new mail is synced.</p>
    </div>
  );
}
