import { useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { BreakdownRow, Series } from "../lib/api";
import { money, moneyCompact } from "../lib/format";
import { Icon } from "./ui";

/** Validated categorical slots (see src/index.css). Assigned by entity, in fixed order - never by rank. */
export const SLOTS = ["var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)", "var(--s5)", "var(--s6)", "var(--s7)"];
export const OTHER = "var(--s-other)";
export const INSTRUMENT_SLOT: Record<string, string> = {
  CREDIT_CARD: SLOTS[0], DEBIT_CARD: SLOTS[1], UPI: SLOTS[2], NETBANKING: SLOTS[3], WALLET: SLOTS[4], OTHER: SLOTS[5],
};

// ------------------------------------------------------------------ stat tiles
export function StatTile({ label, value, hint, hero = false, tone }: {
  label: string; value: string; hint?: string; hero?: boolean; tone?: "good" | "bad";
}) {
  return (
    <div className={`card min-w-0 px-5 py-4 ${hero ? "col-span-2" : ""}`}>
      <p className="text-[13px] text-ink-2">{label}</p>
      <p className={`mt-1 truncate font-semibold tracking-tight text-ink ${hero ? "text-4xl sm:text-5xl" : "text-2xl"}`}>{value}</p>
      {hint && <p className={`mt-1 text-xs ${tone === "good" ? "text-good" : tone === "bad" ? "text-bad" : "text-muted"}`}>{hint}</p>}
    </div>
  );
}

// ------------------------------------------------------------------ legend + table toggle
export function Legend({ items }: { items: { label: string; color: string }[] }) {
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1.5">
      {items.map((i) => (
        <li key={i.label} className="flex items-center gap-1.5 text-xs text-ink-2">
          <span className="h-2.5 w-2.5 rounded-sm" style={{ background: i.color }} />
          {i.label}
        </li>
      ))}
    </ul>
  );
}

export function ViewToggle({ table, onChange }: { table: boolean; onChange: (t: boolean) => void }) {
  return (
    <button className="btn-ghost h-8 px-2 text-xs" onClick={() => onChange(!table)} aria-pressed={table}
      title={table ? "Show chart" : "Show as table"}>
      <Icon name={table ? "chart" : "table"} className="h-4 w-4" />{table ? "Chart" : "Table"}
    </button>
  );
}

// ------------------------------------------------------------------ stacked column chart
type ShapeProps = { x: number; y: number; width: number; height: number; fill: string; payload: Record<string, number>; dataKey: string };

function makeShape(keys: string[]) {
  // 4px rounded data-end on whichever segment is on top for this period; square at the baseline.
  return function Shape(p: unknown) {
    const { x, y, width, height, fill, payload, dataKey } = p as ShapeProps;
    if (!height || height <= 0) return <g />;
    const topKey = [...keys].reverse().find((k) => (payload[k] ?? 0) > 0);
    const gap = 2;
    const h = Math.max(0, height - gap);
    const yy = y + gap;
    if (dataKey !== topKey) return <rect x={x} y={yy} width={width} height={h} fill={fill} />;
    const r = Math.min(4, width / 2, h);
    return <path d={`M${x},${yy + h}V${yy + r}Q${x},${yy} ${x + r},${yy}H${x + width - r}Q${x + width},${yy} ${x + width},${yy + r}V${yy + h}Z`} fill={fill} />;
  };
}

type TipProps = { active?: boolean; label?: string; payload?: { dataKey: string; value: number; color: string }[] };
function StackTip({ active, label, payload, colorOf }: TipProps & { colorOf: (k: string) => string }) {
  if (!active || !payload?.length) return null;
  const rows = payload.filter((p) => p.value > 0).reverse();
  const total = rows.reduce((s, r) => s + r.value, 0);
  return (
    <div className="min-w-[11rem] rounded-lg border border-line bg-raised px-3 py-2 text-xs shadow-lg">
      <p className="mb-1.5 font-semibold text-ink">{label}</p>
      {rows.map((r) => (
        <p key={r.dataKey} className="flex items-center justify-between gap-4 py-0.5">
          <span className="flex items-center gap-1.5 text-ink-2"><span className="h-2 w-2 rounded-sm" style={{ background: colorOf(r.dataKey) }} />{r.dataKey}</span>
          <span className="tabular text-ink">{money(r.value)}</span>
        </p>
      ))}
      {rows.length > 1 && <p className="mt-1 flex justify-between border-t border-line pt-1 font-medium text-ink"><span>Total</span><span className="tabular">{money(total)}</span></p>}
    </div>
  );
}

const val = (row: object, k: string) => Number((row as Record<string, unknown>)[k] ?? 0);

export function StackedColumns({ series, colorOf, keys }: { series: Series; colorOf: (k: string) => string; keys: string[] }) {
  const [table, setTable] = useState(false);
  const data = series.periods.map((p) => ({ label: p.label, ...Object.fromEntries(keys.map((k) => [k, p.values[k] ?? 0])) }));
  const multi = keys.length > 1;
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-3">
        {multi ? <Legend items={keys.map((k) => ({ label: k, color: colorOf(k) }))} /> : <span />}
        <ViewToggle table={table} onChange={setTable} />
      </div>
      {table ? (
        <div className="max-h-80 overflow-auto rounded-lg border border-line">
          <table className="w-full text-sm">
            <thead className="sticky top-0 bg-surface text-left text-xs text-ink-2">
              <tr><th className="px-3 py-2 font-medium">Period</th>{keys.map((k) => <th key={k} className="px-3 py-2 text-right font-medium">{k}</th>)}<th className="px-3 py-2 text-right font-medium">Total</th></tr>
            </thead>
            <tbody className="tabular">
              {data.map((row) => (
                <tr key={row.label} className="border-t border-line">
                  <td className="px-3 py-1.5 text-ink">{row.label}</td>
                  {keys.map((k) => <td key={k} className="px-3 py-1.5 text-right text-ink-2">{money(val(row, k))}</td>)}
                  <td className="px-3 py-1.5 text-right font-medium text-ink">{money(keys.reduce((s, k) => s + val(row, k), 0))}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="h-72">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={data} margin={{ top: 8, right: 4, bottom: 0, left: 4 }} barCategoryGap="20%">
              <CartesianGrid vertical={false} stroke="var(--grid)" />
              <XAxis dataKey="label" tickLine={false} axisLine={{ stroke: "var(--axis)" }} tick={{ fill: "var(--tick)", fontSize: 12 }} interval="preserveStartEnd" minTickGap={12} />
              <YAxis tickFormatter={(v: number) => moneyCompact(v)} tickLine={false} axisLine={false} tick={{ fill: "var(--tick)", fontSize: 12 }} width={56} />
              <Tooltip cursor={{ fill: "rgb(var(--ink) / 0.04)" }} content={<StackTip colorOf={colorOf} />} isAnimationActive={false} />
              {keys.map((k) => (
                <Bar key={k} dataKey={k} stackId="s" fill={colorOf(k)} maxBarSize={24} shape={makeShape(keys)} isAnimationActive={false} />
              ))}
            </BarChart>
          </ResponsiveContainer>
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ ranked bar list (one hue, labels always visible)
export function BarList({ rows, onPick, color = SLOTS[0], empty = "No data for this selection" }: {
  rows: BreakdownRow[]; onPick?: (r: BreakdownRow) => void; color?: string; empty?: string;
}) {
  if (!rows.length) return <p className="py-6 text-center text-sm text-muted">{empty}</p>;
  const max = Math.max(...rows.map((r) => r.amount));
  const total = rows.reduce((s, r) => s + r.amount, 0);
  return (
    <ul className="space-y-2.5">
      {rows.map((r) => (
        <li key={String(r.key)}>
          <button onClick={() => onPick?.(r)} disabled={!onPick} title={`${r.label}: ${money(r.amount)} · ${r.count} txns · ${Math.round((r.amount / total) * 100)}%`}
            className="group grid w-full grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 rounded-md text-left enabled:hover:bg-ink/[0.03]">
            <span className="truncate text-sm text-ink">{r.label}</span>
            <span className="tabular text-sm text-ink">{moneyCompact(r.amount)}</span>
            <span className="col-span-2 h-2 w-full rounded-r bg-transparent">
              <span className="block h-2 rounded-r-[4px]" style={{ width: `${Math.max(1, (r.amount / max) * 100)}%`, background: color }} />
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}

// ------------------------------------------------------------------ tall segmented bar (one whole, split into parts)
export function SegmentedBar({ rows, colorOf, labelOf }: { rows: BreakdownRow[]; colorOf: (k: string) => string; labelOf: (k: string) => string }) {
  const total = rows.reduce((s, r) => s + r.amount, 0);
  if (!total) return <p className="py-6 text-center text-sm text-muted">No spending in this selection</p>;
  const parts = rows.filter((r) => r.amount > 0);
  return (
    <div className="space-y-3">
      <div className="flex h-7 w-full gap-[2px]" role="img" aria-label={parts.map((p) => `${labelOf(String(p.key))} ${Math.round((p.amount / total) * 100)}%`).join(", ")}>
        {parts.map((p) => {
          const share = p.amount / total;
          const key = String(p.key);
          const darkText = colorOf(key) === "var(--s4)"; // near-black ink on yellow
          return (
            <div key={key} tabIndex={0} title={`${labelOf(key)}: ${money(p.amount)} (${Math.round(share * 100)}%)`}
              className="flex items-center overflow-hidden rounded px-1.5 text-[11px] font-semibold outline-none focus-visible:ring-2 focus-visible:ring-accent"
              style={{ width: `${share * 100}%`, background: colorOf(key), color: darkText ? "#0b0b0b" : "#ffffff" }}>
              {share >= 0.09 && `${Math.round(share * 100)}%`}
            </div>
          );
        })}
      </div>
      <ul className="grid grid-cols-2 gap-x-4 gap-y-1.5">
        {parts.map((p) => (
          <li key={String(p.key)} className="flex items-center justify-between gap-2 text-xs">
            <span className="flex items-center gap-1.5 text-ink-2"><span className="h-2.5 w-2.5 rounded-sm" style={{ background: colorOf(String(p.key)) }} />{labelOf(String(p.key))}</span>
            <span className="tabular text-ink">{moneyCompact(p.amount)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
