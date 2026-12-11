import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, ApiError, type AuthStatus, type User } from "../lib/api";
import { ErrorNote, Icon, Spinner } from "../components/ui";

export function Login({ onAuthed }: { onAuthed: (u: User) => void }) {
  const status = useQuery({ queryKey: ["auth-status"], queryFn: () => api<AuthStatus>("/auth/status") });
  const [mode, setMode] = useState<"login" | "register">("login");
  const [form, setForm] = useState({ email: "", password: "", full_name: "", totp: "" });
  const [needTotp, setNeedTotp] = useState(false);
  const firstRun = status.data && !status.data.has_users;
  const registering = mode === "register" || firstRun;

  const submit = useMutation({
    mutationFn: () => registering
      ? api<User>("/auth/register", { method: "POST", body: { email: form.email, password: form.password, full_name: form.full_name || null } })
      : api<User>("/auth/login", { method: "POST", body: { email: form.email, password: form.password, totp: form.totp || null } }),
    onSuccess: onAuthed,
    onError: (e) => {
      if (e instanceof ApiError && typeof e.detail === "object" && (e.detail as { totp_required?: boolean })?.totp_required) setNeedTotp(true);
    },
  });
  const totpPrompt = submit.error instanceof ApiError && (submit.error.detail as { totp_required?: boolean } | null)?.totp_required;
  const err = totpPrompt ? null : submit.error;
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [k]: e.target.value });

  return (
    <div className="flex min-h-full items-center justify-center px-4 py-12">
      <div className="w-full max-w-sm">
        <div className="mb-8 flex items-center gap-3">
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-accent text-accent-ink"><Icon name="mail" className="h-5 w-5" /></span>
          <div>
            <h1 className="text-xl font-semibold tracking-tight">MailLedger</h1>
            <p className="text-sm text-ink-2">Your expenses, read from your inbox.</p>
          </div>
        </div>
        <form className="card space-y-4 p-6" onSubmit={(e) => { e.preventDefault(); submit.mutate(); }}>
          <h2 className="text-base font-semibold">{firstRun ? "Create the first account" : registering ? "Create account" : "Sign in"}</h2>
          {firstRun && <p className="text-sm text-ink-2">The first account becomes the administrator of this server.</p>}
          <div><label className="label" htmlFor="email">Email</label><input id="email" className="input" type="email" autoComplete="email" required value={form.email} onChange={set("email")} /></div>
          <div><label className="label" htmlFor="pw">Password</label><input id="pw" className="input" type="password" required minLength={registering ? 10 : 1} autoComplete={registering ? "new-password" : "current-password"} value={form.password} onChange={set("password")} />
            {registering && <p className="mt-1 text-xs text-muted">At least 10 characters.</p>}</div>
          {registering && (
            <div>
              <label className="label" htmlFor="fn">Your full name, as banks write it</label>
              <input id="fn" className="input" placeholder="e.g. Kambaloori Prasanna Kumar" value={form.full_name} onChange={set("full_name")} />
              <p className="mt-1 text-xs text-muted">Used to keep only emails addressed to you. Add variants later in Settings.</p>
            </div>
          )}
          {needTotp && !registering && (
            <div><label className="label" htmlFor="totp">Authenticator code</label><input id="totp" className="input tabular" inputMode="numeric" autoFocus value={form.totp} onChange={set("totp")} /></div>
          )}
          <ErrorNote error={err} />
          <button className="btn-primary w-full" disabled={submit.isPending}>{submit.isPending && <Spinner />}{registering ? "Create account" : "Sign in"}</button>
          {!firstRun && status.data?.registration_open && (
            <p className="text-center text-sm text-ink-2">
              {registering ? "Already have an account?" : "New here?"}{" "}
              <button type="button" className="font-medium text-accent hover:underline" onClick={() => setMode(registering ? "login" : "register")}>
                {registering ? "Sign in" : "Create an account"}
              </button>
            </p>
          )}
        </form>
      </div>
    </div>
  );
}
