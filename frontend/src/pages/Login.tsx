import { useState, type ReactNode } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Eye, EyeOff, ShieldCheck, Warehouse } from "lucide-react";
import { api, post } from "../api";
import { useAuth } from "../auth";
import { useRoleLabels } from "../roles";
import type { AuthConfig, Role, User } from "../types";

const ROLE_HELP: Record<string, string> = {
  admin: "Everything, including users, warehouses and settings",
  manager: "Approve purchase orders and counts, take sites offline, run forecasts",
  operator: "Place orders, receive deliveries, count and move stock",
  viewer: "Read-only",
};

const useConfig = () => useQuery({ queryKey: ["auth-config"], queryFn: () => api<AuthConfig>("/api/auth/config"), staleTime: 60_000 });

/** Where to go after signing in: the page they asked for, else a sensible home for their role. */
function useAfterLogin(fallback: string) {
  const nav = useNavigate();
  const [params] = useSearchParams();
  return () => {
    const next = params.get("next");
    // only follow plain in-app paths: "/orders?id=3" yes; "//evil.com", "/\\evil.com", "https:..." no
    const safe = !!next && /^\/(?![/\\])[^\\\s]*$/.test(next) && !next.startsWith("/login");
    nav(safe ? next! : fallback, { replace: true });
  };
}

function Shell({ children, admin }: { children: ReactNode; admin?: boolean }) {
  return (
    <div className={`login-wrap${admin ? " admin" : ""}`}>
      <div className="login">
        <div className="brand"><div className="logo">{admin ? <ShieldCheck size={18} /> : <Warehouse size={18} />}</div>
          {admin ? "Warehouse Control · Admin" : "Warehouse Control"}</div>
        {children}
      </div>
    </div>
  );
}

function PasswordInput({ id, value, onChange, autoComplete, label = "Password", hint }:
  { id: string; value: string; onChange: (v: string) => void; autoComplete: string; label?: string; hint?: string }) {
  const [show, setShow] = useState(false);
  return (
    <div className="field"><label htmlFor={id}>{label}</label>
      <div className="pw">
        <input id={id} className="input" type={show ? "text" : "password"} autoComplete={autoComplete} required value={value} onChange={(e) => onChange(e.target.value)} />
        <button type="button" className="btn ghost icon" onClick={() => setShow((s) => !s)} aria-label={show ? "Hide password" : "Show password"}>{show ? <EyeOff /> : <Eye />}</button>
      </div>
      {hint && <span className="hint">{hint}</span>}
    </div>
  );
}

function DemoAccounts({ cfg, roles, onPick, busy }: { cfg?: AuthConfig; roles: Role[]; onPick: (email: string, pw: string) => void; busy: boolean }) {
  const { roleName } = useRoleLabels();
  if (!cfg?.demo || !cfg.demo_password) return null;
  const accounts = cfg.demo_accounts.filter((a) => roles.includes(a.role));
  return (
    <div className="card" style={{ marginTop: 16 }}>
      <b>Try the demo</b>
      <p className="secondary" style={{ margin: "4px 0 0", fontSize: 13 }}>
        Sign in instantly with a shared demo account. Demo password: <code>{cfg.demo_password}</code></p>
      <div className="demo-accounts">
        {accounts.map((a) => (
          <button key={a.email} type="button" disabled={busy} onClick={() => onPick(a.email, cfg.demo_password!)}>
            <div className="avatar" aria-hidden>{a.role[0].toUpperCase()}</div>
            <div><b>{roleName(a.role)}</b> <span className="muted" style={{ fontSize: 12 }}>{a.email}</span><small>{ROLE_HELP[a.role]}</small></div>
          </button>
        ))}
      </div>
    </div>
  );
}

function SignInForm({ admin }: { admin?: boolean }) {
  const { login, enterAsGuest } = useAuth();
  const { data: cfg } = useConfig();
  const done = useAfterLogin(admin ? "/users" : "/");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e?: React.FormEvent, creds?: { email: string; password: string }) => {
    e?.preventDefault();
    setBusy(true); setError("");
    try { await login(creds?.email ?? email, creds?.password ?? password, { admin }); done(); }
    catch (err) { setError(err instanceof Error ? err.message : "Sign-in failed."); }
    finally { setBusy(false); }
  };
  const lookAround = async () => {
    setBusy(true); setError("");
    try { await enterAsGuest(); done(); }
    catch (err) { setError(err instanceof Error ? err.message : "Couldn't open the guest view."); }
    finally { setBusy(false); }
  };
  return (
    <>
      <form className="card" onSubmit={submit} style={{ padding: 24 }}>
        <h1 style={{ fontSize: 20, margin: "0 0 4px" }}>{admin ? "Administrator sign-in" : "Sign in"}</h1>
        <p className="secondary" style={{ margin: "0 0 18px" }}>
          {admin ? "Manage users, warehouses, products and system settings." : "Inventory, orders, robots and forecasting for your warehouses."}</p>
        <div className="field"><label htmlFor="email">Email</label>
          <input id="email" className="input" type="email" autoComplete="username" required autoFocus value={email} onChange={(e) => setEmail(e.target.value)} /></div>
        <PasswordInput id="password" value={password} onChange={setPassword} autoComplete="current-password" />
        <div className="form-err" role="alert">{error}</div>
        <button className="btn primary" style={{ width: "100%" }} disabled={busy}>{busy ? "Signing in…" : admin ? "Sign in as administrator" : "Sign in"}</button>
        {!admin && cfg?.allow_guest && <div className="guest-entry">
          <button type="button" className="btn" disabled={busy} onClick={lookAround}><Eye />Look around as a guest</button>
          <span className="hint">No account needed. View only, with personal details hidden.</span>
        </div>}
        <div className="login-links">
          <Link to="/forgot">Forgot your password?</Link>
          {!admin && cfg?.allow_signup && <Link to="/signup">Request an account</Link>}
        </div>
      </form>
      <p className="login-switch">
        {admin ? <><Link to="/login"><ArrowLeft size={14} />Back to the regular sign-in</Link></>
          : <>Administrator? <Link to="/admin/login">Use the admin sign-in</Link></>}
      </p>
      <DemoAccounts cfg={cfg} roles={admin ? ["admin"] : ["manager", "operator", "viewer"]} busy={busy} onPick={(em, pw) => submit(undefined, { email: em, password: pw })} />
    </>
  );
}

export function LoginPage() {
  return <Shell><SignInForm /></Shell>;
}

export function AdminLoginPage() {
  return <Shell admin><SignInForm admin /></Shell>;
}

export function SignupPage() {
  const { data: cfg } = useConfig();
  const [f, setF] = useState({ name: "", email: "", password: "", again: "", note: "" });
  const [error, setError] = useState("");
  const [sent, setSent] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (f.password !== f.again) { setError("The passwords don't match."); return; }
    setBusy(true); setError("");
    try { const r = await post<{ message: string }>("/api/auth/signup", { name: f.name, email: f.email, password: f.password, note: f.note || undefined }); setSent(r.message); }
    catch (err) { setError(err instanceof Error ? err.message : "Couldn't send the request."); }
    finally { setBusy(false); }
  };
  if (cfg && !cfg.allow_signup) return <Shell><div className="card" style={{ padding: 24 }}><h1 style={{ fontSize: 20, marginTop: 0 }}>Account requests are off</h1>
    <p className="secondary">Ask an administrator to add you. They'll send you a link to set your password.</p><Link to="/login">Back to sign in</Link></div></Shell>;
  return (
    <Shell>
      {sent ? (
        <div className="card" style={{ padding: 24 }}><h1 style={{ fontSize: 20, marginTop: 0 }}>Request sent</h1><p className="secondary">{sent}</p><Link to="/login">Back to sign in</Link></div>
      ) : (
        <form className="card" onSubmit={submit} style={{ padding: 24 }}>
          <h1 style={{ fontSize: 20, margin: "0 0 4px" }}>Request an account</h1>
          <p className="secondary" style={{ margin: "0 0 18px" }}>An administrator reviews every request and decides what you can access.</p>
          <div className="field"><label htmlFor="sn">Your name</label><input id="sn" className="input" autoComplete="name" required autoFocus value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></div>
          <div className="field"><label htmlFor="se">Work email</label><input id="se" className="input" type="email" autoComplete="email" required value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></div>
          <PasswordInput id="sp" value={f.password} onChange={(v) => setF({ ...f, password: v })} autoComplete="new-password" hint="At least 10 characters." />
          <PasswordInput id="sp2" label="Repeat password" value={f.again} onChange={(v) => setF({ ...f, again: v })} autoComplete="new-password" />
          <div className="field"><label htmlFor="sno">What do you need access for? (optional)</label><input id="sno" className="input" value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} placeholder="e.g. night-shift picker at NORTH" /></div>
          <div className="form-err" role="alert">{error}</div>
          <button className="btn primary" style={{ width: "100%" }} disabled={busy || f.password.length < 10}>{busy ? "Sending…" : "Send request"}</button>
          <div className="login-links"><Link to="/login">Already have an account? Sign in</Link></div>
        </form>
      )}
    </Shell>
  );
}

export function ForgotPage() {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setBusy(true); setError("");
    try { setSent((await post<{ message: string }>("/api/auth/forgot", { email })).message); }
    catch (err) { setError(err instanceof Error ? err.message : "Something went wrong."); }
    finally { setBusy(false); }
  };
  return (
    <Shell>
      {sent ? (
        <div className="card" style={{ padding: 24 }}><h1 style={{ fontSize: 20, marginTop: 0 }}>Request received</h1>
          <p className="secondary">{sent} The link works once and expires after 24 hours.</p><Link to="/login">Back to sign in</Link></div>
      ) : (
        <form className="card" onSubmit={submit} style={{ padding: 24 }}>
          <h1 style={{ fontSize: 20, margin: "0 0 4px" }}>Forgot your password?</h1>
          <p className="secondary" style={{ margin: "0 0 18px" }}>Enter your email. An administrator is notified and sends you a link to choose a new password.</p>
          <div className="field"><label htmlFor="fe">Email</label><input id="fe" className="input" type="email" autoComplete="email" required autoFocus value={email} onChange={(e) => setEmail(e.target.value)} /></div>
          <div className="form-err" role="alert">{error}</div>
          <button className="btn primary" style={{ width: "100%" }} disabled={busy}>{busy ? "Sending…" : "Ask for a reset link"}</button>
          <div className="login-links"><Link to="/login">Back to sign in</Link></div>
        </form>
      )}
    </Shell>
  );
}

/** /invite/:token and /reset/:token: choose a password, then you're signed in. */
export function SetPasswordPage() {
  const { token = "" } = useParams();
  const { adopt } = useAuth();
  const nav = useNavigate();
  const { data: info, error: linkError, isLoading } = useQuery({ queryKey: ["link", token], retry: false,
    queryFn: () => api<{ kind: "invite" | "reset"; email: string; name: string; expires_at: string }>(`/api/auth/link?token=${encodeURIComponent(token)}`) });
  const [pw, setPw] = useState("");
  const [again, setAgain] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (pw !== again) { setError("The passwords don't match."); return; }
    setBusy(true); setError("");
    try { const r = await post<{ user: User }>("/api/auth/link", { token, password: pw }); adopt(r.user); nav("/", { replace: true }); }
    catch (err) { setError(err instanceof Error ? err.message : "Couldn't set the password."); }
    finally { setBusy(false); }
  };
  return (
    <Shell>
      {isLoading ? <div className="card" style={{ padding: 24 }}>Checking your link…</div>
        : linkError || !info ? (
          <div className="card" style={{ padding: 24 }}><h1 style={{ fontSize: 20, marginTop: 0 }}>This link doesn't work</h1>
            <p className="secondary">{linkError instanceof Error ? linkError.message : "It may have expired."}</p>
            <Link to="/forgot">Ask for a new link</Link> · <Link to="/login">Sign in</Link></div>
        ) : (
          <form className="card" onSubmit={submit} style={{ padding: 24 }}>
            <h1 style={{ fontSize: 20, margin: "0 0 4px" }}>{info.kind === "invite" ? `Welcome, ${info.name}` : "Choose a new password"}</h1>
            <p className="secondary" style={{ margin: "0 0 18px" }}>{info.kind === "invite" ? "You've been invited to Warehouse Control. Choose a password to finish setting up your account." : `For ${info.email}. You'll be signed out on every other device.`}</p>
            <div className="field"><label htmlFor="em">Email</label><input id="em" className="input" value={info.email} readOnly autoComplete="username" /></div>
            <PasswordInput id="np" label="New password" value={pw} onChange={setPw} autoComplete="new-password" hint="At least 10 characters." />
            <PasswordInput id="np2" label="Repeat password" value={again} onChange={setAgain} autoComplete="new-password" />
            <div className="form-err" role="alert">{error}</div>
            <button className="btn primary" style={{ width: "100%" }} disabled={busy || pw.length < 10}>{busy ? "Saving…" : info.kind === "invite" ? "Create my account" : "Save and sign in"}</button>
          </form>
        )}
    </Shell>
  );
}
