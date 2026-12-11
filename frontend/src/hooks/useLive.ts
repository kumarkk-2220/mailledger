import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

/** Server-Sent Events: the backend pushes when this user's data changes; we refetch everything visible.
 *  If the stream drops, React Query falls back to interval polling (see App's refetchInterval). */
export function useLiveUpdates(enabled: boolean) {
  const qc = useQueryClient();
  const [connected, setConnected] = useState(false);
  const [lastUpdate, setLastUpdate] = useState<Date | null>(null);

  useEffect(() => {
    if (!enabled) return;
    let es: EventSource | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let attempts = 0;
    const open = () => {
      es = new EventSource("/api/events");
      es.addEventListener("hello", () => { setConnected(true); attempts = 0; });
      es.addEventListener("data", () => {
        setLastUpdate(new Date());
        qc.invalidateQueries();
      });
      es.onerror = () => {
        setConnected(false);
        es?.close();
        attempts += 1;
        retry = setTimeout(open, Math.min(30000, 1000 * 2 ** attempts));
      };
    };
    open();
    return () => {
      clearTimeout(retry);
      es?.close();
    };
  }, [enabled, qc]);

  return { connected, lastUpdate };
}
