import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ArrowRight, Bot, Boxes, CheckCircle2, Circle, ClipboardList, Clock, PackageCheck, ShoppingCart, Truck, X } from "lucide-react";
import { api, post } from "../api";
import { useToast } from "../components/Toasts";
import { LineChart } from "../components/LineChart";
import { Delta, ErrorBox, Kpi, PageHead, Pill, Segmented, Spinner, type Level } from "../components/ui";
import { actorLabel, fmtCompact, fmtDay, fmtDuration, fmtInt, fmtMoney, timeAgo } from "../format";
import { useAuth } from "../auth";
import { useRoleLabels } from "../roles";
import type { AuditEntry, Dashboard, Home, Warehouse } from "../types";

export function DashboardPage() {
  const [range, setRange] = useState<"auto" | "24h" | "7d" | "14d" | "30d">("auto");
  const { data, error } = useQuery({ queryKey: ["dashboard", range], queryFn: () => api<Dashboard>(`/api/dashboard?range=${range}`), refetchInterval: 30_000,
    placeholderData: (prev) => prev });
  const { data: whs } = useQuery({ queryKey: ["warehouses"], queryFn: () => api<Warehouse[]>("/api/warehouses") });
  const { data: recent } = useQuery({ queryKey: ["activity", "recent"], queryFn: () => api<AuditEntry[]>("/api/activity?limit=8") });

  if (error) return <ErrorBox error={error} />;
  if (!data) return <Spinner />;
  const k = data.kpis;

  return (
    <>
      <PageHead title={greeting()} subtitle="Here's what needs you, then how the network is doing." />
      <YourWork />
      <div className="kpis">
        <Kpi icon={<ShoppingCart />} label="Orders (24 h)" value={fmtCompact(k.orders_24h)} title={fmtInt(k.orders_24h)} spark={data.trends.orders}
          delta={<Delta now={k.orders_24h} prev={k.orders_prev_24h} />} sub={`${fmtInt(k.open_orders)} open right now`} href="/orders" />
        <Kpi icon={<Truck />} label="Shipped (24 h)" value={fmtCompact(k.shipped_24h)} title={fmtInt(k.shipped_24h)} spark={data.trends.shipped}
          delta={<Delta now={k.shipped_24h} prev={k.shipped_prev_24h} />} sub={`${fmtInt(k.ready_to_ship)} ready to ship`} href="/orders?status=picked" />
        <Kpi icon={<Clock />} label="Typical time to ship" value={fmtDuration(k.median_cycle_s)}
          sub={k.p95_cycle_s ? `95% within ${fmtDuration(k.p95_cycle_s)} · orders placed in the last 24 h` : "no orders shipped in the last 24 h"} />
        <Kpi icon={<AlertTriangle />} label="Backordered" value={fmtInt(k.backordered)} sub={k.backordered ? "waiting for stock" : "every order has stock"} href="/orders?status=backordered" />
        <Kpi icon={<Bot />} label="Robots busy" value={`${k.robots_busy}/${k.robots_total}`} sub={`${fmtInt(k.queued_jobs)} pick jobs queued`} href="/warehouses" />
        <Kpi icon={<Boxes />} label="Inventory accuracy" value={k.inventory_accuracy != null ? `${k.inventory_accuracy}%` : "—"}
          sub={`${fmtMoney(k.stock_value)} of stock · ${k.counts_30d ? `${k.counts_30d} counts in 30 d` : "no counts yet"}`} href="/counts" />
        <Kpi icon={<PackageCheck />} label="Below reorder point" value={fmtInt(k.low_stock)} sub="product × site combinations" href="/inventory?filter=low" />
        <Kpi icon={<ClipboardList />} label="POs to approve" value={fmtInt(k.drafts)} sub="drafts from your team or the agent" href="/purchasing?status=draft" />
      </div>

      <div className="cols">
        <div className="card">
          <div className="card-head"><h2>Orders {data.series.range === "24h" ? "per hour" : "per day"}</h2>
            <div className="right">
              <span className="legend"><span className="ln" style={{ "--c": "var(--series-1)" } as React.CSSProperties}>Received</span>
                <span className="ln" style={{ "--c": "var(--series-2)" } as React.CSSProperties}>Shipped</span></span>
              <Segmented label="Time range" value={range === "auto" ? data.series.range : range} onChange={setRange}
                options={[{ value: "24h", label: "24 h" }, { value: "7d", label: "7 d" }, { value: "14d", label: "14 d" }, { value: "30d", label: "30 d" }]} />
            </div></div>
          <LineChart labels={data.series.points.map((p) => data.series.range === "24h"
            ? new Date(p.t).toLocaleTimeString(undefined, { hour: "numeric" }) : fmtDay(p.t))} series={[
            { name: "Received", color: "var(--series-1)", values: data.series.points.map((p) => p.received) },
            { name: "Shipped", color: "var(--series-2)", values: data.series.points.map((p) => p.shipped) },
          ]} />
        </div>
        <div className="card">
          <div className="card-head"><h2>Needs attention</h2></div>
          <ul className="feed attn">
            {data.attention.length ? data.attention.map((a, i) => (
              <li key={i}><div><Pill level={a.level as Level}>{{ critical: "Critical", serious: "Exception", warning: "Warning", info: "To do" }[a.level]}</Pill>
                <span className="what"><b>{a.title}</b></span>
                <div className="why">{a.detail} <Link to={a.link}>View</Link></div></div></li>
            )) : <li className="ok-line"><CheckCircle2 /> Everything is running normally.</li>}
          </ul>
        </div>
      </div>

      <div className="cols">
        <div className="card">
          <div className="card-head"><h2>Warehouses</h2><div className="right"><Link to="/warehouses">Live floor maps</Link></div></div>
          <div className="table-wrap" style={{ boxShadow: "none" }}>
            <table>
              <thead><tr><th>Site</th><th>Status</th><th className="r">Robots busy</th><th className="r">Jobs queued</th><th className="r">Units on hand</th></tr></thead>
              <tbody>
                {whs?.map((w) => (
                  <tr key={w.id}><td><b>{w.code}</b> <span className="muted">{w.name}</span></td>
                    <td>{w.online ? <Pill level="good">Online</Pill> : <Pill level="critical">Offline</Pill>}</td>
                    <td className="r">{w.robots.filter((r) => r.status === "picking").length}/{w.robots.length}</td>
                    <td className="r">{w.queued_jobs}</td><td className="r" title={fmtInt(w.units_on_hand)}>{fmtCompact(w.units_on_hand)}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
        <div className="card">
          <div className="card-head"><h2>Recent activity</h2><div className="right"><Link to="/activity">All activity</Link></div></div>
          <ul className="feed">
            {recent?.map((a) => (
              <li key={a.id}><span className="t">{timeAgo(a.created_at)}</span>
                <div>{a.summary}<div className="why">{actorLabel(a.actor)}</div></div></li>
            ))}
          </ul>
        </div>
      </div>
    </>
  );
}

function greeting() {
  const h = new Date().getHours();
  return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
}

/** What this person should do next, by role, plus the admin's first-steps checklist. */
function YourWork() {
  const { user } = useAuth();
  const { roleName } = useRoleLabels();
  const { data } = useQuery({ queryKey: ["home"], queryFn: () => api<Home>("/api/home"), refetchInterval: 60_000 });
  const hideKey = `wms-setup-hidden-${user?.id ?? 0}`;
  const [hidden, setHidden] = useState(() => { try { return localStorage.getItem(hideKey) === "1"; } catch { return false; } });
  if (!data) return null;
  const setup = data.setup;
  const showSetup = setup && !hidden && setup.done < setup.total;
  if (!data.tasks.length && !showSetup && data.role === "viewer") return null;
  const hide = () => { setHidden(true); try { localStorage.setItem(hideKey, "1"); } catch { /* session only */ } };
  return (
    <div className={`cols your-work${showSetup ? "" : " single"}`}>
      <div className="card">
        <div className="card-head"><h2>Your work</h2><span className="hint">as {roleName(data.role)}</span>
          {data.tasks.length > 0 && <span className="hint">· {data.tasks.reduce((n, t) => n + t.count, 0)} items</span>}</div>
        {data.tasks.length ? (
          <div className="work-grid">{data.tasks.map((t) => <WorkCard key={t.kind} t={t} />)}</div>
        ) : (
          <div className="all-clear"><CheckCircle2 /><div><b>All caught up</b><span>Nothing is waiting for you right now. New work shows up here as it arrives.</span></div></div>
        )}
      </div>
      {showSetup && setup && (
        <div className="card setup">
          <div className="card-head"><h2>Set up your warehouse</h2><span className="hint">{setup.done} of {setup.total} done</span>
            <div className="right"><button className="btn ghost icon sm" onClick={hide} aria-label="Hide the setup checklist"><X /></button></div></div>
          <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={setup.total} aria-valuenow={setup.done}><i style={{ width: `${(setup.done / setup.total) * 100}%` }} /></div>
          <ul className="checklist">
            {setup.items.map((i) => (
              <li key={i.key} className={i.done ? "done" : ""}>
                {i.done ? <CheckCircle2 className="ok" /> : <Circle />}
                <div><b>{i.title}</b>{!i.done && <span>{i.detail}</span>}</div>
                {!i.done && i.link && <Link to={i.link} className="btn sm">Open</Link>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

const waited = (iso: string | null) => {
  if (!iso) return null;
  const m = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  return m < 1 ? "just now" : m < 60 ? `${m} min` : m < 48 * 60 ? `${Math.round(m / 60)} h` : `${Math.round(m / 1440)} days`;
};

/** One kind of work: count, how long the oldest has waited, progress, the next items, and a quick action. */
function WorkCard({ t }: { t: Home["tasks"][number] }) {
  const qc = useQueryClient();
  const toast = useToast();
  const act = useMutation({
    mutationFn: () => post<{ shipped?: number }>(t.action!.post!),
    onSuccess: (r) => { for (const k of ["home", "orders", "dashboard"]) qc.invalidateQueries({ queryKey: [k] });
      toast("good", r.shipped != null ? `${r.shipped} order${r.shipped === 1 ? "" : "s"} shipped` : "Done"); },
    onError: (e: Error) => toast("critical", "Couldn't do that", e.message),
  });
  const age = waited(t.oldest_at);
  const more = t.count - t.preview.length;
  return (
    <div className={`wcard ${t.level}`}>
      <Link to={t.link} className="wcard-head">
        <span className="n num">{fmtCompact(t.count)}</span>
        <span className="t"><b>{t.title}</b><span>{t.detail}</span></span>
        <ArrowRight className="go" />
      </Link>
      {(age || t.progress) && (
        <div className="wcard-meta">
          {age && <span className={`age${t.level !== "info" ? " hot" : ""}`}><Clock size={12} />oldest waiting {age}</span>}
          {t.progress && <span className="prog"><span className="progress"><i style={{ width: `${(t.progress.done / Math.max(1, t.progress.total)) * 100}%` }} /></span>
            {t.progress.done}/{t.progress.total} {t.progress.label}</span>}
        </div>
      )}
      {t.preview.length > 0 && (
        <ul className="wcard-list">
          {t.preview.map((p, i) => <li key={i}><Link to={p.link}><b>{p.label}</b><span>{p.sub}</span></Link></li>)}
          {more > 0 && <li className="more"><Link to={t.link}>+ {more} more</Link></li>}
        </ul>
      )}
      {t.action && (
        <div className="wcard-foot">
          {t.action.post
            ? <button className="btn sm primary" disabled={act.isPending} onClick={() => (!t.action!.confirm || confirm(t.action!.confirm)) && act.mutate()}>{act.isPending ? "Working…" : t.action.label}</button>
            : <Link className="btn sm" to={t.action.link!}>{t.action.label}</Link>}
        </div>
      )}
    </div>
  );
}
