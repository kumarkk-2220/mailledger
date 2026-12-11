import { useCallback, useMemo } from "react";
import { useSearchParams } from "react-router-dom";

export type Granularity = "week" | "month" | "quarter" | "year";
export const RANGES = [
  { id: "30d", label: "Last 30 days" },
  { id: "mtd", label: "This month" },
  { id: "lastm", label: "Last month" },
  { id: "90d", label: "Last 90 days" },
  { id: "fytd", label: "This financial year" },
  { id: "12m", label: "Last 12 months" },
  { id: "all", label: "All time" },
  { id: "custom", label: "Custom range" },
] as const;
export type RangeId = (typeof RANGES)[number]["id"];

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

export function rangeDates(range: RangeId, fyStart: number, from?: string, to?: string): { date_from?: string; date_to?: string } {
  const now = new Date();
  const y = now.getFullYear(), m = now.getMonth();
  switch (range) {
    case "30d": return { date_from: iso(new Date(y, m, now.getDate() - 29)), date_to: iso(now) };
    case "90d": return { date_from: iso(new Date(y, m, now.getDate() - 89)), date_to: iso(now) };
    case "mtd": return { date_from: iso(new Date(y, m, 1)), date_to: iso(now) };
    case "lastm": return { date_from: iso(new Date(y, m - 1, 1)), date_to: iso(new Date(y, m, 0)) };
    case "12m": return { date_from: iso(new Date(y, m - 11, 1)), date_to: iso(now) };
    case "fytd": {
      const startYear = m + 1 >= fyStart ? y : y - 1;
      return { date_from: iso(new Date(startYear, fyStart - 1, 1)), date_to: iso(now) };
    }
    case "custom": return { date_from: from, date_to: to };
    default: return {};
  }
}

const MULTI = ["instrument_type", "bank", "category_id", "mail_account_id", "instrument_id"] as const;
export type MultiKey = (typeof MULTI)[number];

export function useFilters(fyStart: number) {
  const [sp, setSp] = useSearchParams();
  const range = (sp.get("range") as RangeId) || "fytd";
  const granularity = (sp.get("g") as Granularity) || "month";
  const from = sp.get("from") ?? undefined;
  const to = sp.get("to") ?? undefined;
  const direction = sp.get("direction") ?? "";
  const q = sp.get("q") ?? "";
  const multi = useMemo(() => Object.fromEntries(MULTI.map((k) => [k, sp.getAll(k)])) as Record<MultiKey, string[]>, [sp]);

  const params = useMemo(
    () => ({ ...rangeDates(range, fyStart, from, to), ...multi, direction: direction || undefined, q: q || undefined }),
    [range, fyStart, from, to, multi, direction, q],
  );

  const update = useCallback(
    (changes: Record<string, string | string[] | undefined>) => {
      setSp((prev) => {
        const next = new URLSearchParams(prev);
        for (const [k, v] of Object.entries(changes)) {
          next.delete(k);
          if (Array.isArray(v)) v.forEach((x) => next.append(k, x));
          else if (v) next.set(k, v);
        }
        return next;
      }, { replace: true });
    },
    [setSp],
  );

  const activeCount = MULTI.reduce((n, k) => n + (multi[k].length ? 1 : 0), 0) + (direction ? 1 : 0);
  return { range, granularity, from, to, direction, q, multi, params, update, activeCount };
}
