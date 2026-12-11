import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Navigate, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { Spinner } from "./components/ui";
import { useLiveUpdates } from "./hooks/useLive";
import { api, ApiError, type User } from "./lib/api";
import { AppProvider } from "./lib/context";
import { Activity } from "./pages/Activity";
import { Login } from "./pages/Login";
import { Overview } from "./pages/Overview";
import { Review } from "./pages/Review";
import { Settings } from "./pages/Settings";
import { Statements } from "./pages/Statements";
import { Transactions } from "./pages/Transactions";

export default function App() {
  const qc = useQueryClient();
  const me = useQuery({
    queryKey: ["me"],
    queryFn: async () => {
      try { return await api<User>("/auth/me"); }
      catch (e) { if (e instanceof ApiError && e.status === 401) return null; throw e; }
    },
    retry: false,
    refetchInterval: false,
  });
  const live = useLiveUpdates(!!me.data);

  if (me.isLoading) return <div className="flex h-full items-center justify-center text-muted"><Spinner className="h-6 w-6" /></div>;
  // never qc.clear(): it would detach the observer of ["me"] above; drop everything else instead
  const resetOthers = () => qc.removeQueries({ predicate: (q) => q.queryKey[0] !== "me" });
  if (!me.data) return <Login onAuthed={(u) => { resetOthers(); qc.setQueryData(["me"], u); }} />;

  const logout = async () => {
    await api("/auth/logout", { method: "POST" });
    resetOthers();
    qc.setQueryData(["me"], null);
  };

  return (
    <AppProvider user={me.data} live={live}>
      <PollingFallback connected={live.connected} />
      <Layout onLogout={logout}>
        <Routes>
          <Route path="/" element={<Overview />} />
          <Route path="/transactions" element={<Transactions />} />
          <Route path="/statements" element={<Statements />} />
          <Route path="/review" element={<Review />} />
          <Route path="/activity" element={<Activity />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </Layout>
    </AppProvider>
  );
}

/** When the live stream is down, poll on the user's configured interval. */
function PollingFallback({ connected }: { connected: boolean }) {
  const qc = useQueryClient();
  const settings = qc.getQueryData<{ effective: Record<string, unknown> }>(["settings"]);
  const seconds = Number(settings?.effective["ui.refresh_poll_seconds"] ?? 60);
  useQuery({
    queryKey: ["__poll"],
    queryFn: () => { qc.invalidateQueries({ predicate: (q) => q.queryKey[0] !== "__poll" && q.queryKey[0] !== "me" }); return Date.now(); },
    refetchInterval: connected ? false : seconds * 1000,
    enabled: !connected,
  });
  return null;
}
