import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Card, Empty, Segmented, Spinner, StatusPill } from "../components/ui";
import { api, type Account, type Job } from "../lib/api";
import { dateTime, relTime } from "../lib/format";

export function Activity() {
  const [type, setType] = useState<"sync" | "categorize" | "statement">("sync");
  const jobs = useQuery({ queryKey: ["jobs", type], queryFn: () => api<Job[]>("/jobs", { params: { limit: 100, job_type: type } }), refetchInterval: 15000 });
  const accounts = useQuery({ queryKey: ["accounts"], queryFn: () => api<Account[]>("/accounts") });
  const name = (id: number | null) => accounts.data?.find((a) => a.id === id)?.label ?? accounts.data?.find((a) => a.id === id)?.email_address ?? (id ? `#${id}` : "All mailboxes");

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Sync activity</h1>
        <p className="text-sm text-ink-2">Every sync run is logged with what it found. Mailboxes sync on a schedule, on login, and when you press “Sync now”.</p>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {accounts.data?.map((a) => (
          <div key={a.id} className="card px-4 py-3">
            <div className="flex items-center justify-between gap-2">
              <p className="truncate text-sm font-medium">{a.label ?? a.email_address}</p>
              <StatusPill status={a.status} />
            </div>
            <p className="mt-1 text-xs text-ink-2">Last sync {relTime(a.last_synced_at)} · next {relTime(a.next_sync_at)}</p>
            {a.last_error && <p className="mt-1 line-clamp-2 text-xs text-bad">{a.last_error}</p>}
          </div>
        ))}
      </div>

      <Card title="Job log" actions={<Segmented size="sm" value={type} onChange={setType} options={[{ value: "sync", label: "Mail sync" }, { value: "statement", label: "Statements" }, { value: "categorize", label: "AI queue" }]} />}>
        {jobs.isLoading ? <Spinner /> : !jobs.data?.length ? <Empty title="No runs yet" /> : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-xs text-ink-2">
                <tr className="border-b border-line">
                  <th className="py-2 pr-3 font-medium">Started</th><th className="py-2 pr-3 font-medium">Trigger</th>
                  <th className="py-2 pr-3 font-medium">{type === "statement" ? "File" : "Mailbox"}</th><th className="py-2 pr-3 font-medium">Status</th>
                  {type === "sync" ? <>
                    <th className="py-2 pr-3 text-right font-medium" title="Messages listed (new + look-back window)">Listed</th>
                    <th className="py-2 pr-3 text-right font-medium" title="Bank/UPI emails downloaded">Matched</th>
                    <th className="py-2 pr-3 text-right font-medium">New txns</th>
                    <th className="py-2 pr-3 text-right font-medium" title="Same payment reported by another email">Merged</th>
                    <th className="py-2 pr-3 text-right font-medium" title="Addressed to someone else">Not yours</th>
                    <th className="py-2 pr-3 text-right font-medium">Failed</th>
                  </> : <th className="py-2 pr-3 font-medium">Result</th>}
                  <th className="py-2 text-right font-medium">Duration</th>
                </tr>
              </thead>
              <tbody className="tabular">
                {jobs.data.map((j) => {
                  const a = j.accounts.reduce((s, x) => ({
                    listed: s.listed + x.emails_listed, matched: s.matched + x.emails_matched, created: s.created + x.txns_created,
                    dup: s.dup + x.duplicates, notOwner: s.notOwner + x.not_owner, failed: s.failed + x.parse_failures,
                  }), { listed: 0, matched: 0, created: 0, dup: 0, notOwner: 0, failed: 0 });
                  const err = j.error ?? j.accounts.find((x) => x.error)?.error;
                  return (
                    <tr key={j.id} className="border-b border-line/70 align-top last:border-0">
                      <td className="whitespace-nowrap py-2 pr-3 text-ink-2" title={j.started_at ?? j.requested_at}>{dateTime(j.started_at ?? j.requested_at)}</td>
                      <td className="py-2 pr-3 capitalize text-ink-2">{j.trigger}</td>
                      <td className="max-w-[12rem] truncate py-2 pr-3 text-ink-2">{j.job_type === "statement" ? String((j.summary as Record<string, unknown>).file ?? "Statement") : name(j.mail_account_id)}</td>
                      <td className="py-2 pr-3"><StatusPill status={j.status} />{err && <p className="mt-1 max-w-xs text-xs text-bad">{err}</p>}</td>
                      {type === "sync" ? <>
                        <td className="py-2 pr-3 text-right">{a.listed}</td><td className="py-2 pr-3 text-right">{a.matched}</td>
                        <td className="py-2 pr-3 text-right font-medium text-ink">{a.created}</td><td className="py-2 pr-3 text-right">{a.dup}</td>
                        <td className="py-2 pr-3 text-right">{a.notOwner}</td><td className="py-2 pr-3 text-right">{a.failed}</td>
                      </> : <td className="py-2 pr-3 text-xs text-ink-2">{Object.entries(j.summary).filter(([k, v]) => v && typeof v === "number" && !k.endsWith("_id")).map(([k, v]) => `${k.replaceAll("_", " ")} ${v}`).join(" · ")}</td>}
                      <td className="py-2 text-right text-ink-2">{j.duration_ms != null ? `${(j.duration_ms / 1000).toFixed(1)}s` : "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
