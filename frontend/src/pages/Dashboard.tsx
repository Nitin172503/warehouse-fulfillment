import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowRight, Bot, Boxes, CheckCircle2, Circle, ClipboardList, Clock, PackageCheck, ShoppingCart, Truck, X } from "lucide-react";
import { api } from "../api";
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
  if (!data.tasks.length && !showSetup) return null;
  const hide = () => { setHidden(true); try { localStorage.setItem(hideKey, "1"); } catch { /* session only */ } };
  const lvl: Record<string, Level> = { critical: "critical", warning: "warning", info: "info" };
  return (
    <div className={`cols your-work${showSetup && data.tasks.length ? "" : " single"}`}>
      {data.tasks.length > 0 && (
        <div className="card">
          <div className="card-head"><h2>Your work</h2><span className="hint">as {roleName(data.role)}</span></div>
          <div className="task-grid">
            {data.tasks.map((t) => (
              <Link key={t.kind} to={t.link} className={`task ${t.level}`}>
                <span className="n num">{fmtCompact(t.count)}</span>
                <span className="t"><b>{t.title}</b><span>{t.detail}</span></span>
                <ArrowRight className="go" />
                <span className="sr-only">{lvl[t.level]}</span>
              </Link>
            ))}
          </div>
        </div>
      )}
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
