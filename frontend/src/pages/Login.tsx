import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Warehouse } from "lucide-react";
import { api } from "../api";
import { useAuth } from "../auth";

interface Config { demo: boolean; demo_accounts: { email: string; name: string; role: string }[]; demo_password: string | null }

const ROLE_HELP: Record<string, string> = {
  admin: "Everything, including users and warehouses",
  manager: "Approve purchase orders, take sites offline, run forecasts",
  operator: "Place orders, receive deliveries, count stock",
  viewer: "Read-only",
};

export function LoginPage() {
  const { login } = useAuth();
  const nav = useNavigate();
  const [params] = useSearchParams();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const { data: cfg } = useQuery({ queryKey: ["auth-config"], queryFn: () => api<Config>("/api/auth/config"), staleTime: Infinity });

  const submit = async (e?: React.FormEvent, creds?: { email: string; password: string }) => {
    e?.preventDefault();
    setBusy(true); setError("");
    try {
      await login(creds?.email ?? email, creds?.password ?? password);
      const next = params.get("next");
      nav(next && next.startsWith("/") && !next.startsWith("//") ? next : "/", { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in failed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login-wrap">
      <div className="login">
        <div className="brand"><div className="logo"><Warehouse size={18} /></div>Warehouse Control</div>
        <form className="card" onSubmit={submit} style={{ padding: 24 }}>
          <h1 style={{ fontSize: 20, margin: "0 0 4px" }}>Sign in</h1>
          <p className="secondary" style={{ margin: "0 0 18px" }}>Inventory, orders, robots and forecasting for your warehouses.</p>
          <div className="field"><label htmlFor="email">Email</label>
            <input id="email" className="input" type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} /></div>
          <div className="field"><label htmlFor="password">Password</label>
            <input id="password" className="input" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></div>
          <div className="form-err" role="alert">{error}</div>
          <button className="btn primary" style={{ width: "100%" }} disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
        </form>
        {cfg?.demo && cfg.demo_password && (
          <div className="card" style={{ marginTop: 16 }}>
            <b>Try the demo</b>
            <p className="secondary" style={{ margin: "4px 0 0", fontSize: 13 }}>Pick a role to sign in instantly. Each role sees and can do different things.</p>
            <div className="demo-accounts">
              {cfg.demo_accounts.map((a) => (
                <button key={a.email} type="button" disabled={busy} onClick={() => submit(undefined, { email: a.email, password: cfg.demo_password! })}>
                  <div className="avatar" aria-hidden>{a.role[0].toUpperCase()}</div>
                  <div><b style={{ textTransform: "capitalize" }}>{a.role}</b><small>{ROLE_HELP[a.role]}</small></div>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
