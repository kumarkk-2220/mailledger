import { useQuery } from "@tanstack/react-query";
import { createContext, useContext, type ReactNode } from "react";
import { api, type Category, type SettingsPayload, type User } from "./api";
import { setCurrency } from "./format";

type Ctx = {
  user: User;
  settings: SettingsPayload | undefined;
  categories: Category[];
  catById: Map<number, Category>;
  fyStart: number;
  live: { connected: boolean; lastUpdate: Date | null };
};

const AppCtx = createContext<Ctx | null>(null);

export function AppProvider({ user, live, children }: { user: User; live: Ctx["live"]; children: ReactNode }) {
  const settings = useQuery({ queryKey: ["settings"], queryFn: () => api<SettingsPayload>("/settings") });
  const cats = useQuery({ queryKey: ["categories"], queryFn: () => api<Category[]>("/categories") });
  const fyStart = Number(settings.data?.effective["app.fiscal_year_start_month"] ?? 4);
  setCurrency(String(settings.data?.effective["app.currency"] ?? "INR"));
  const categories = cats.data ?? [];
  return (
    <AppCtx.Provider value={{ user, settings: settings.data, categories, catById: new Map(categories.map((c) => [c.id, c])), fyStart, live }}>
      {children}
    </AppCtx.Provider>
  );
}

export function useApp(): Ctx {
  const v = useContext(AppCtx);
  if (!v) throw new Error("useApp outside AppProvider");
  return v;
}
