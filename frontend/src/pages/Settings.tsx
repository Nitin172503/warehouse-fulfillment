import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, Factory, Package, Users } from "lucide-react";
import { api, patch } from "../api";
import { useToast } from "../components/Toasts";
import { ErrorBox, PageHead, Spinner } from "../components/ui";
import type { InventoryRules } from "../types";

/** Admin-only: system-wide rules, plus shortcuts to everything an admin manages. */
export function SettingsPage() {
  const qc = useQueryClient();
  const toast = useToast();
  const { data, error } = useQuery({ queryKey: ["inventory-settings"], queryFn: () => api<InventoryRules>("/api/settings/inventory") });
  const [form, setForm] = useState<Record<keyof InventoryRules, string> | null>(null);
  useEffect(() => { if (data && !form) setForm(Object.fromEntries(Object.entries(data).map(([k, v]) => [k, String(v)])) as Record<keyof InventoryRules, string>); }, [data, form]);
  const save = useMutation({
    mutationFn: () => patch<InventoryRules>("/api/settings/inventory", {
      approval_units: parseInt(form!.approval_units, 10), approval_value: parseFloat(form!.approval_value),
      daily_counts_per_site: parseInt(form!.daily_counts_per_site, 10), stale_count_days: parseInt(form!.stale_count_days, 10) }),
    onSuccess: () => { for (const k of ["inventory-settings", "inventory-alerts", "counts"]) qc.invalidateQueries({ queryKey: [k] }); toast("good", "Settings saved"); },
    onError: (e: Error) => toast("critical", "Couldn't save settings", e.message),
  });
  const { data: authCfg } = useQuery({ queryKey: ["auth-settings"], queryFn: () => api<{ allow_signup: boolean }>("/api/settings/auth") });
  const signup = useMutation({
    mutationFn: (allow: boolean) => patch("/api/settings/auth", { allow_signup: allow }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["auth-settings"] }); qc.invalidateQueries({ queryKey: ["auth-config"] }); toast("good", "Sign-in settings saved"); },
    onError: (e: Error) => toast("critical", "Couldn't save", e.message),
  });
  if (error) return <ErrorBox error={error} />;
  if (!form) return <Spinner />;
  const field = (k: keyof InventoryRules, label: string, hint: string, step = 1) => (
    <div className="field"><label htmlFor={k}>{label}</label>
      <input id={k} className="input num" type="number" min={k === "stale_count_days" ? 1 : 0} step={step} value={form[k]} onChange={(e) => setForm({ ...form, [k]: e.target.value })} />
      <p className="hint">{hint}</p></div>
  );
  const valid = Object.values(form).every((v) => v !== "" && Number(v) >= 0) && Number(form.stale_count_days) >= 1;
  return (
    <>
      <PageHead title="Settings" subtitle="System-wide rules. Only administrators can change these." />
      <div className="cols">
        <div className="card">
          <div className="card-head"><h3>Stock counts</h3></div>
          <div className="grid-2">
            {field("approval_units", "Approval needed above (units)", "Operators' count differences larger than this wait for a manager.")}
            {field("approval_value", "…or above (value, $)", "Differences worth more than this also need approval.", 50)}
            {field("daily_counts_per_site", "Cycle counts per site per day", "Bins picked each day, fast movers and suspicious bins first.")}
            {field("stale_count_days", "Flag bins not counted for (days)", "Shown as an alert on the inventory page.")}
          </div>
          <button className="btn primary" disabled={!valid || save.isPending} onClick={() => save.mutate()}>Save</button>
        </div>
        <div className="stack">
        <div className="card">
          <div className="card-head"><h3>Sign-in</h3></div>
          <label className="chk"><input type="checkbox" checked={!!authCfg?.allow_signup} disabled={!authCfg || signup.isPending}
            onChange={(e) => signup.mutate(e.target.checked)} /> Let people request an account on the sign-up page</label>
          <p className="hint" style={{ fontSize: 12, color: "var(--text-muted)" }}>Requests can't sign in until you approve them on the Users page and pick their role.
            Sign-in pages: <code>/login</code> for everyone, <code>/admin/login</code> for administrators.</p>
        </div>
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
