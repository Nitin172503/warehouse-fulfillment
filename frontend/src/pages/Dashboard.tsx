import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Bot, Boxes, CheckCircle2, ClipboardList, Clock, PackageCheck, ShoppingCart, Truck } from "lucide-react";
import { api } from "../api";
import { LineChart } from "../components/LineChart";
import { ErrorBox, Kpi, PageHead, Pill, Spinner, type Level } from "../components/ui";
import { actorLabel, fmtDay, fmtDuration, fmtInt, fmtMoney, timeAgo } from "../format";
import type { AuditEntry, Dashboard, Warehouse } from "../types";

export function DashboardPage() {
  const { data, error } = useQuery({ queryKey: ["dashboard"], queryFn: () => api<Dashboard>("/api/dashboard"), refetchInterval: 30_000 });
  const { data: whs } = useQuery({ queryKey: ["warehouses"], queryFn: () => api<Warehouse[]>("/api/warehouses") });
  const { data: recent } = useQuery({ queryKey: ["activity", "recent"], queryFn: () => api<AuditEntry[]>("/api/activity?limit=8") });

  if (error) return <ErrorBox error={error} />;
  if (!data) return <Spinner />;
  const k = data.kpis;

  return (
    <>
      <PageHead title="Dashboard" subtitle="How the network is doing right now." />
      <div className="kpis">
        <Kpi icon={<ShoppingCart />} label="Orders (24 h)" value={fmtInt(k.orders_24h)} sub={`${fmtInt(k.open_orders)} open right now`} href="/orders" />
        <Kpi icon={<Truck />} label="Shipped (24 h)" value={fmtInt(k.shipped_24h)} sub={`${fmtInt(k.ready_to_ship)} ready to ship`} href="/orders?status=picked" />
        <Kpi icon={<Clock />} label="Order to ship" value={fmtDuration(k.avg_cycle_s)} sub={k.p95_cycle_s ? `95% within ${fmtDuration(k.p95_cycle_s)}` : "average, last 24 h"} />
        <Kpi icon={<AlertTriangle />} label="Backordered" value={fmtInt(k.backordered)} sub={k.backordered ? "waiting for stock" : "every order has stock"} href="/orders?status=backordered" />
        <Kpi icon={<Bot />} label="Robots busy" value={`${k.robots_busy}/${k.robots_total}`} sub={`${fmtInt(k.queued_jobs)} pick jobs queued`} href="/warehouses" />
        <Kpi icon={<Boxes />} label="Inventory accuracy" value={k.inventory_accuracy != null ? `${k.inventory_accuracy}%` : "—"}
          sub={`${fmtMoney(k.stock_value)} of stock · ${k.counts_30d ? `${k.counts_30d} counts in 30 d` : "no counts yet"}`} href="/counts" />
        <Kpi icon={<PackageCheck />} label="Below reorder point" value={fmtInt(k.low_stock)} sub="product × site combinations" href="/inventory?filter=low" />
        <Kpi icon={<ClipboardList />} label="POs to approve" value={fmtInt(k.drafts)} sub="drafts from your team or the agent" href="/purchasing?status=draft" />
      </div>

      <div className="cols">
        <div className="card">
          <div className="card-head"><h2>Orders per day</h2><span className="hint">last 14 days</span>
            <div className="right legend"><span className="ln" style={{ "--c": "var(--series-1)" } as React.CSSProperties}>Received</span>
              <span className="ln" style={{ "--c": "var(--series-2)" } as React.CSSProperties}>Shipped</span></div></div>
          <LineChart labels={data.orders_per_day.map((d) => fmtDay(d.day))} series={[
            { name: "Received", color: "var(--series-1)", values: data.orders_per_day.map((d) => d.received) },
            { name: "Shipped", color: "var(--series-2)", values: data.orders_per_day.map((d) => d.shipped) },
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
                    <td className="r">{w.queued_jobs}</td><td className="r">{fmtInt(w.units_on_hand)}</td></tr>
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
