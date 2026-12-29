import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, Factory, Package, Users } from "lucide-react";
import { api, patch, post } from "../api";
import { useToast } from "../components/Toasts";
import { ErrorBox, PageHead, Spinner } from "../components/ui";
import { DEFAULT_ROLE_LABELS, ROLE_ORDER, useRoleLabels } from "../roles";
import type { InventoryRules, Role } from "../types";

/** Admin-only: system-wide rules, plus shortcuts to everything an admin manages. */
export function SettingsPage() {
  const qc = useQueryClient();
  const toast = useToast();
  const { data, error } = useQuery({ queryKey: ["inventory-settings"], queryFn: () => api<InventoryRules>("/api/settings/inventory") });
  type NumKey = Exclude<keyof InventoryRules, "auto_count">;
  const [form, setForm] = useState<Record<NumKey, string> | null>(null);
  useEffect(() => { if (data && !form) setForm(Object.fromEntries(Object.entries(data).filter(([k]) => k !== "auto_count").map(([k, v]) => [k, String(v)])) as Record<NumKey, string>); }, [data, form]);
  const auto = useMutation({
    mutationFn: (on: boolean) => patch<InventoryRules>("/api/settings/inventory", { auto_count: on }),
    onSuccess: (r) => { for (const k of ["inventory-settings", "inventory-alerts", "counts", "home"]) qc.invalidateQueries({ queryKey: [k] });
      toast("good", r.auto_count ? "Cameras now count automatically" : "Counting is back to your team",
        r.auto_count ? "They work through the to-count list every minute, overdue bins first." : undefined); },
    onError: (e: Error) => toast("critical", "Couldn't change counting", e.message),
  });
  const save = useMutation({
    mutationFn: () => patch<InventoryRules>("/api/settings/inventory", {
      approval_units: parseInt(form!.approval_units, 10), approval_value: parseFloat(form!.approval_value),
      daily_counts_per_site: parseInt(form!.daily_counts_per_site, 10), stale_count_days: parseInt(form!.stale_count_days, 10),
      expiry_warning_days: parseInt(form!.expiry_warning_days, 10) }),
    onSuccess: () => { for (const k of ["inventory-settings", "inventory-alerts", "counts"]) qc.invalidateQueries({ queryKey: [k] }); toast("good", "Settings saved"); },
    onError: (e: Error) => toast("critical", "Couldn't save settings", e.message),
  });
  const { data: authCfg } = useQuery({ queryKey: ["auth-settings"], queryFn: () => api<{ allow_signup: boolean; allow_guest: boolean }>("/api/settings/auth") });
  const signup = useMutation({
    mutationFn: (change: { allow_signup?: boolean; allow_guest?: boolean }) => patch("/api/settings/auth", change),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["auth-settings"] }); qc.invalidateQueries({ queryKey: ["auth-config"] }); toast("good", "Sign-in settings saved"); },
    onError: (e: Error) => toast("critical", "Couldn't save", e.message),
  });
  if (error) return <ErrorBox error={error} />;
  if (!form) return <Spinner />;
  const field = (k: NumKey, label: string, hint: string, step = 1) => (
    <div className="field"><label htmlFor={k}>{label}</label>
      <input id={k} className="input num" type="number" min={k === "stale_count_days" ? 1 : 0} step={step} value={form[k]} onChange={(e) => setForm({ ...form, [k]: e.target.value })} />
      <p className="hint">{hint}</p></div>
  );
  const valid = Object.values(form).every((v) => v !== "" && Number(v) >= 0) && Number(form.stale_count_days) >= 1 && Number(form.expiry_warning_days) >= 1;
  return (
    <>
      <PageHead title="Settings" subtitle="System-wide rules. Only administrators can change these." />
      <div className="cols">
        <div className="card">
          <div className="card-head"><h3>Stock counts</h3></div>
          <label className="toggle-row">
            <input type="checkbox" checked={!!data?.auto_count} disabled={!data || auto.isPending} onChange={(e) => auto.mutate(e.target.checked)} />
            <span><b>Count automatically with shelf cameras</b>
              <span>Bins are counted the moment they're scheduled, so nothing waits in a queue. Matches close the task; small differences fix stock; differences above the approval limit wait for a manager. Simulated in this setup.</span></span>
          </label>
          <div className="grid-2">
            {field("approval_units", "Approval needed above (units)", "Operators' count differences larger than this wait for a manager.")}
            {field("approval_value", "…or above (value, $)", "Differences worth more than this also need approval.", 50)}
            {field("daily_counts_per_site", "Cycle counts per site per day", "Bins picked each day, fast movers and suspicious bins first.")}
            {field("stale_count_days", "Flag bins not counted for (days)", "Shown as an alert on the inventory page.")}
            {field("expiry_warning_days", "Warn before expiry (days)", "Lots expiring within this many days show on the Expiry page and as an alert.")}
          </div>
          <button className="btn primary" disabled={!valid || save.isPending} onClick={() => save.mutate()}>Save</button>
        </div>
        <div className="stack">
        <RoleNames />
        <div className="card">
          <div className="card-head"><h3>Sign-in</h3></div>
          <label className="chk"><input type="checkbox" checked={!!authCfg?.allow_signup} disabled={!authCfg || signup.isPending}
            onChange={(e) => signup.mutate({ allow_signup: e.target.checked })} /> Let people request an account on the sign-up page</label>
          <p className="hint" style={{ fontSize: 12, color: "var(--text-muted)" }}>Requests can't sign in until you approve them on the Users page and pick their role.
            Sign-in pages: <code>/login</code> for everyone, <code>/admin/login</code> for administrators.</p>
          <label className="chk"><input type="checkbox" checked={!!authCfg?.allow_guest} disabled={!authCfg || signup.isPending}
            onChange={(e) => signup.mutate({ allow_guest: e.target.checked })} /> Let anyone look around as a guest, without an account</label>
          <p className="hint" style={{ fontSize: 12, color: "var(--text-muted)" }}>Guests can't change anything. The names and contact details of customers, staff and suppliers
            are hidden, and so are notes. They do see products, unit costs, stock levels and values, orders, forecasts and reports.</p>
        </div>
        <EmailCard />
        <VersionCard />
        <div className="card">
          <div className="card-head"><h3>Also managed by admins</h3></div>
          <div className="admin-links">
            <Link to="/users"><Users /><div><b>Users & roles</b><span>Add people, change roles, reset passwords, deactivate accounts</span></div></Link>
            <Link to="/warehouses"><Factory /><div><b>Warehouses</b><span>Add sites, take them offline, watch robots</span></div></Link>
            <Link to="/products"><Package /><div><b>Products</b><span>Catalog, costs, lead times</span></div></Link>
            <Link to="/activity"><Activity /><div><b>Activity log</b><span>Every change by people, robots and agents</span></div></Link>
          </div>
        </div>
        </div>
      </div>
    </>
  );
}

const ROLE_WHAT: Record<Role, string> = {
  viewer: "Can look at everything, change nothing",
  operator: "Orders, receiving, counting and moving stock",
  manager: "Also approvals, sites, forecasts, products",
  admin: "Everything, including users and settings",
};

/** Rename the roles to match your organisation. Only the names change, not what each role can do. */
function RoleNames() {
  const qc = useQueryClient();
  const toast = useToast();
  const { labels } = useRoleLabels();
  const [form, setForm] = useState<Record<Role, string> | null>(null);
  useEffect(() => { if (!form) setForm(labels); }, [labels, form]);
  const save = useMutation({
    mutationFn: () => patch<Record<Role, string>>("/api/settings/roles", form),
    onSuccess: (r) => { setForm(r); qc.invalidateQueries({ queryKey: ["auth-config"] }); toast("good", "Role names saved", "Everyone sees the new names right away."); },
    onError: (e: Error) => toast("critical", "Couldn't save role names", e.message),
  });
  if (!form) return null;
  const names = ROLE_ORDER.map((r) => form[r].trim().toLowerCase() || DEFAULT_ROLE_LABELS[r].toLowerCase());
  const dupes = new Set(names).size !== names.length;
  const changed = ROLE_ORDER.some((r) => (form[r].trim() || DEFAULT_ROLE_LABELS[r]) !== labels[r]);
  return (
    <div className="card">
      <div className="card-head"><h3>Role names</h3></div>
      <p className="hint" style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 0 }}>Call the roles whatever your team calls them, like “Picker” instead of Operator. Only the names change, not what each role can do.</p>
      {ROLE_ORDER.map((r) => (
        <div className="field role-name" key={r}>
          <label htmlFor={`role-${r}`}>{DEFAULT_ROLE_LABELS[r]}<span>{ROLE_WHAT[r]}</span></label>
          <input id={`role-${r}`} className="input" maxLength={30} value={form[r]} placeholder={DEFAULT_ROLE_LABELS[r]} onChange={(e) => setForm({ ...form, [r]: e.target.value })} />
        </div>
      ))}
      {dupes && <p className="form-err">Each role needs a different name.</p>}
      <div style={{ display: "flex", gap: 8 }}>
        <button className="btn primary" disabled={!changed || dupes || save.isPending} onClick={() => save.mutate()}>Save names</button>
        <button className="btn" disabled={save.isPending || ROLE_ORDER.every((r) => labels[r] === DEFAULT_ROLE_LABELS[r])}
          onClick={() => setForm({ ...DEFAULT_ROLE_LABELS })}>Use the standard names</button>
      </div>
    </div>
  );
}

/** Which version of the app is running, so it's easy to tell whether a deploy went live. */
function VersionCard() {
  const { data } = useQuery({ queryKey: ["health"], queryFn: () => api<{ ok: boolean; demo: boolean; version: { commit: string; started_at: string } }>("/api/health") });
  if (!data) return null;
  const started = new Date(data.version.started_at);
  return (
    <div className="card version-card">
      <div className="card-head"><h3>Version</h3><span className={`pill ${data.ok ? "good" : "critical"}`}>{data.ok ? "Running" : "Problem"}</span></div>
      <dl className="kv">
        <dt>Code</dt><dd><a href={`https://github.com/Nitin172503/warehouse-fulfillment/commit/${data.version.commit}`} target="_blank" rel="noreferrer" className="mono">{data.version.commit}</a></dd>
        <dt>Running since</dt><dd>{started.toLocaleString()}</dd>
        <dt>Mode</dt><dd>{data.demo ? "Demo" : "Live"}</dd>
      </dl>
    </div>
  );
}

/** Email status, the daily summary switch, and a test button. */
function EmailCard() {
  const qc = useQueryClient();
  const toast = useToast();
  const { data } = useQuery({ queryKey: ["email-settings"], queryFn: () => api<{ configured: boolean; from: string | null; public_url: string | null }>("/api/settings/email") });
  const { data: auth } = useQuery({ queryKey: ["auth-settings"], queryFn: () => api<{ allow_signup: boolean; daily_summary: boolean }>("/api/settings/auth") });
  const test = useMutation({
    mutationFn: () => post<{ sent_to: string }>("/api/settings/email/test", {}),
    onSuccess: (r) => toast("good", "Test email sent", `Check ${r.sent_to}.`),
    onError: (e: Error) => toast("critical", "Couldn't send", e.message),
  });
  const daily = useMutation({
    mutationFn: (on: boolean) => patch("/api/settings/auth", { daily_summary: on }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["auth-settings"] }); toast("good", "Saved"); },
  });
  if (!data) return null;
  return (
    <div className="card">
      <div className="card-head"><h3>Email</h3><span className={`pill ${data.configured ? "good" : "neutral"}`}>{data.configured ? "Set up" : "Not set up"}</span></div>
      {data.configured ? (
        <dl className="kv"><dt>Sends from</dt><dd>{data.from}</dd><dt>Links point to</dt><dd>{data.public_url ?? "the address people use to open the app"}</dd></dl>
      ) : (
        <p className="hint" style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 0 }}>
          Invites and reset links are shown on screen to copy. To email them automatically, add <code>WMS_EMAIL_API_KEY</code> (from resend.com, free)
          and <code>WMS_EMAIL_FROM</code> in Render → Environment, then redeploy.</p>
      )}
      <label className="chk" style={{ margin: "6px 0 12px" }}>
        <input type="checkbox" checked={!!auth?.daily_summary} disabled={!auth || daily.isPending} onChange={(e) => daily.mutate(e.target.checked)} />
        Email managers and admins a daily summary (after 07:00 UTC)</label>
      <div><button className="btn" disabled={!data.configured || test.isPending} onClick={() => test.mutate()}>Send me a test email</button></div>
    </div>
  );
}
