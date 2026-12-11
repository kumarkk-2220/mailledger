import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { NavLink } from "react-router-dom";
import { api, type Account } from "../lib/api";
import { useApp } from "../lib/context";
import { relTime } from "../lib/format";
import { Icon, Spinner } from "./ui";

const NAV = [
  { to: "/", label: "Overview", icon: "overview" },
  { to: "/transactions", label: "Transactions", icon: "list" },
  { to: "/statements", label: "Statements", icon: "file" },
  { to: "/review", label: "Review", icon: "inbox", badge: true },
  { to: "/activity", label: "Sync activity", icon: "activity" },
  { to: "/settings", label: "Settings", icon: "settings" },
];

function ThemeToggle() {
  const [theme, setTheme] = useState<string>(() => document.documentElement.dataset.theme ?? "system");
  const cycle = () => {
    const next = theme === "system" ? "dark" : theme === "dark" ? "light" : "system";
    setTheme(next);
    if (next === "system") delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = next;
    try { localStorage.setItem("ml-theme", next); } catch { /* private mode */ }
  };
  return (
    <button className="btn-ghost h-8 px-2" onClick={cycle} title={`Theme: ${theme}`} aria-label={`Theme: ${theme}`}>
      <Icon name={theme === "dark" ? "moon" : "sun"} />
      <span className="text-xs">{theme === "system" ? "Auto" : theme === "dark" ? "Dark" : "Light"}</span>
    </button>
  );
}

export function Layout({ children, onLogout }: { children: ReactNode; onLogout: () => void }) {
  const { user, live } = useApp();
  const qc = useQueryClient();
  const counts = useQuery({ queryKey: ["review-counts"], queryFn: () => api<Record<string, number>>("/review/counts") });
  const accounts = useQuery({ queryKey: ["accounts"], queryFn: () => api<Account[]>("/accounts") });
  const sync = useMutation({ mutationFn: () => api("/sync", { method: "POST" }), onSuccess: () => qc.invalidateQueries({ queryKey: ["jobs"] }) });
  const reviewCount = (counts.data?.needs_review ?? 0) + (counts.data?.not_owner ?? 0) + (counts.data?.unassigned ?? 0);
  const lastSync = accounts.data?.map((a) => a.last_synced_at).filter(Boolean).sort().at(-1) ?? null;
  const broken = accounts.data?.some((a) => a.status === "auth_required" || a.status === "error");

  return (
    <div className="flex min-h-full flex-col lg:flex-row">
      <aside className="border-b border-line bg-surface lg:sticky lg:top-0 lg:h-screen lg:w-60 lg:shrink-0 lg:border-b-0 lg:border-r">
        <div className="flex items-center gap-2.5 px-4 py-4 lg:px-5 lg:py-5">
          <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-accent text-accent-ink"><Icon name="mail" className="h-4 w-4" /></span>
          <span className="text-[15px] font-semibold tracking-tight">MailLedger</span>
        </div>
        <nav className="flex gap-1 overflow-x-auto px-3 pb-3 lg:flex-col lg:px-3">
          {NAV.map((n) => (
            <NavLink key={n.to} to={n.to} end={n.to === "/"}
              className={({ isActive }) => `flex shrink-0 items-center gap-2.5 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${isActive ? "bg-ink/[0.06] text-ink" : "text-ink-2 hover:bg-ink/[0.04] hover:text-ink"}`}>
              <Icon name={n.icon} />
              {n.label}
              {n.badge && reviewCount > 0 && <span className="ml-auto rounded-full bg-accent/10 px-1.5 text-[11px] font-semibold text-accent tabular">{reviewCount}</span>}
            </NavLink>
          ))}
        </nav>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex flex-wrap items-center gap-2 border-b border-line bg-page/85 px-4 py-2.5 backdrop-blur sm:px-6">
          <div className="flex items-center gap-2 text-xs text-ink-2" title={live.connected ? "Live updates connected" : "Live updates reconnecting - polling meanwhile"}>
            <span className={`h-2 w-2 rounded-full ${live.connected ? "bg-good" : "bg-muted"}`} />
            {live.connected ? "Live" : "Polling"}
            <span className="text-muted">· last sync {relTime(lastSync)}</span>
            {broken && <NavLink to="/settings?tab=mailboxes" className="flex items-center gap-1 text-bad"><Icon name="alert" className="h-3.5 w-3.5" />Mailbox needs attention</NavLink>}
          </div>
          <div className="ml-auto flex items-center gap-1">
            <NavLink to="/statements" className="btn-ghost h-8 px-2.5 text-[13px]" title="Import a bank or card statement (PDF, CSV, Excel)">
              <Icon name="upload" /><span className="hidden sm:inline">Import statement</span>
            </NavLink>
            <button className="btn-outline h-8 px-3 text-[13px]" onClick={() => sync.mutate()} disabled={sync.isPending || !accounts.data?.length}>
              {sync.isPending ? <Spinner className="h-3.5 w-3.5" /> : <Icon name="refresh" />}Sync now
            </button>
            <ThemeToggle />
            <span className="hidden px-2 text-xs text-ink-2 sm:inline">{user.display_name ?? user.email}</span>
            <button className="btn-ghost h-8 px-2" onClick={onLogout} title="Sign out" aria-label="Sign out"><Icon name="logout" /></button>
          </div>
        </header>
        <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6">{children}</main>
      </div>
    </div>
  );
}
