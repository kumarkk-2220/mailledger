export const INSTRUMENT_LABEL: Record<string, string> = {
  CREDIT_CARD: "Credit card",
  DEBIT_CARD: "Debit card",
  UPI: "UPI",
  NETBANKING: "Net banking",
  WALLET: "Wallet",
  OTHER: "Other",
  BANK_ACCOUNT: "Bank account",
};

let currency = "INR";
export function setCurrency(c: string) {
  currency = c || "INR";
}

const full = () => new Intl.NumberFormat("en-IN", { style: "currency", currency, maximumFractionDigits: 2 });
const whole = () => new Intl.NumberFormat("en-IN", { style: "currency", currency, maximumFractionDigits: 0 });

export const money = (n: number | string) => full().format(Number(n));
export const moneyWhole = (n: number | string) => whole().format(Number(n));

/** Compact for axis ticks and tiles: ₹950, ₹12.4K, ₹3.1L, ₹2.4Cr (Indian units for INR). */
export function moneyCompact(n: number): string {
  const sym = currency === "INR" ? "₹" : new Intl.NumberFormat("en", { style: "currency", currency }).formatToParts(0)[0].value;
  const a = Math.abs(n);
  const sign = n < 0 ? "−" : "";
  const fmt = (x: number) => (x >= 100 ? x.toFixed(0) : x.toFixed(1).replace(/\.0$/, ""));
  if (currency === "INR") {
    if (a >= 1e7) return `${sign}${sym}${fmt(a / 1e7)}Cr`;
    if (a >= 1e5) return `${sign}${sym}${fmt(a / 1e5)}L`;
  } else if (a >= 1e6) return `${sign}${sym}${fmt(a / 1e6)}M`;
  if (a >= 1e3) return `${sign}${sym}${fmt(a / 1e3)}K`;
  return `${sign}${sym}${Math.round(a)}`;
}

export const dateTime = (s: string) =>
  new Date(s).toLocaleString("en-IN", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
export const dateOnly = (s: string) =>
  new Date(s.length === 10 ? `${s}T00:00:00` : s).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" });
/** Statement-only rows have a date but no time of day. */
export const txnWhen = (t: { txn_datetime: string; time_known?: boolean }) => (t.time_known === false ? dateOnly(t.txn_datetime) : dateTime(t.txn_datetime));
export const dateShort = (s: string) => new Date(s).toLocaleDateString("en-IN", { day: "2-digit", month: "short" });

export function relTime(s: string | null): string {
  if (!s) return "never";
  const diff = (Date.now() - new Date(s).getTime()) / 1000;
  const fut = diff < 0;
  const d = Math.abs(diff);
  const v = d < 60 ? `${Math.round(d)}s` : d < 3600 ? `${Math.round(d / 60)} min` : d < 86400 ? `${Math.round(d / 3600)} h` : `${Math.round(d / 86400)} d`;
  return fut ? `in ${v}` : `${v} ago`;
}

export function instrumentText(t: { instrument_type: string; bank_name: string | null; card_last4: string | null; account_last4: string | null }) {
  const last = t.card_last4 ?? t.account_last4;
  return [t.bank_name, INSTRUMENT_LABEL[t.instrument_type] ?? t.instrument_type, last ? `••${last}` : null].filter(Boolean).join(" · ");
}
