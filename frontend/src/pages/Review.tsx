import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Badge, Card, Empty, ErrorNote, Segmented, Spinner } from "../components/ui";
import { api, type ReviewEmail } from "../lib/api";
import { dateTime } from "../lib/format";

type Tab = "needs_review" | "not_owner" | "llm_pending";

export function Review() {
  const qc = useQueryClient();
  const [tab, setTab] = useState<Tab>("needs_review");
  const [expanded, setExpanded] = useState<number | null>(null);
  const counts = useQuery({ queryKey: ["review-counts"], queryFn: () => api<Record<string, number>>("/review/counts") });
  const list = useQuery({ queryKey: ["review", tab], queryFn: () => api<ReviewEmail[]>("/review/emails", { params: { status: tab } }) });
  const claim = useMutation({
    mutationFn: ({ id, alias }: { id: number; alias: boolean }) => api(`/review/emails/${id}/claim`, { method: "POST", body: { add_name_as_alias: alias } }),
    onSuccess: () => qc.invalidateQueries(),
  });
  const dismiss = useMutation({ mutationFn: (id: number) => api(`/review/emails/${id}/dismiss`, { method: "POST" }), onSuccess: () => qc.invalidateQueries() });
  const c = counts.data ?? {};

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Review</h1>
        <p className="text-sm text-ink-2">Emails the parser couldn't handle on its own, and transactions waiting for a category.</p>
      </div>

      {!!c.unassigned && (
        <div className="card flex flex-wrap items-center justify-between gap-3 px-5 py-4">
          <div>
            <p className="font-medium">{c.unassigned} transactions without a category</p>
            <p className="text-sm text-ink-2">Pick one and similar transactions from the same merchant follow automatically.</p>
          </div>
          <Link to="/transactions?category_id=-1&range=all" className="btn-primary">Categorise</Link>
        </div>
      )}

      <Card title="Emails" actions={
        <Segmented size="sm" value={tab} onChange={setTab} options={[
          { value: "needs_review", label: `Couldn't read (${c.needs_review ?? 0})` },
          { value: "not_owner", label: `Someone else's (${c.not_owner ?? 0})` },
          { value: "llm_pending", label: `AI queue (${c.llm_pending ?? 0})` },
        ]} />
      }>
        {tab === "not_owner" && <p className="mb-3 text-sm text-ink-2">These alerts were addressed to a different name than yours. If one is actually yours, claim it — you can also save that name as one of your aliases.</p>}
        {tab === "llm_pending" && <p className="mb-3 text-sm text-ink-2">The local AI model reads these in the background, one at a time.</p>}
        <ErrorNote error={claim.error || dismiss.error} />
        {list.isLoading ? <Spinner /> : !list.data?.length ? <Empty title="Nothing to review" /> : (
          <ul className="divide-y divide-line">
            {list.data.map((e) => (
              <li key={e.id} className="py-3">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <button className="min-w-0 flex-1 text-left" onClick={() => setExpanded(expanded === e.id ? null : e.id)}>
                    <p className="truncate text-sm font-medium text-ink">{e.subject || "(no subject)"}</p>
                    <p className="text-xs text-ink-2">
                      {e.from_address} · {e.received_at && dateTime(e.received_at)}
                      {e.folder && e.folder !== "INBOX" && <> · <Badge>{e.folder}</Badge></>}
                    </p>
                    {e.parse_error && <p className="mt-1 text-xs text-muted">{e.parse_error}</p>}
                  </button>
                  {tab !== "llm_pending" && (
                    <div className="flex shrink-0 gap-2">
                      {tab === "not_owner" && e.addressee_name && (
                        <button className="btn-outline h-8 text-xs" onClick={() => claim.mutate({ id: e.id, alias: true })}>Mine — add “{e.addressee_name}”</button>
                      )}
                      <button className="btn-outline h-8 text-xs" onClick={() => claim.mutate({ id: e.id, alias: false })}>{tab === "not_owner" ? "Mine" : "Retry"}</button>
                      <button className="btn-ghost h-8 text-xs" onClick={() => dismiss.mutate(e.id)}>Dismiss</button>
                    </div>
                  )}
                </div>
                {expanded === e.id && <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap rounded-lg border border-line bg-raised p-3 font-sans text-[13px] text-ink-2">{e.body_text}</pre>}
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
