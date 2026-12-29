import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Download, PackageX, Printer, TrendingDown, TrendingUp } from "lucide-react";
import { api } from "../api";
import { useAuth } from "../auth";
import { LineChart } from "../components/LineChart";
import { ErrorBox, Kpi, PageHead, Segmented, Spinner } from "../components/ui";
import { actorLabel, fmtDateTime, fmtDay, fmtInt, fmtMoney, timeAgo } from "../format";
import type { Warehouse } from "../types";

interface Bucket { lost_units: number; lost_value: number; found_units: number; found_value: number; net_units: number; net_value: number; corrections: number }
interface Shrink {
  days: number; generated_at: string;
  summary: Bucket & { stock_value: number; shrink_pct: number | null; written_off_value: number };
  by_reason: (Bucket & { reason: string; label: string })[];
  by_site: (Bucket & { warehouse_id: number; warehouse: string })[];
  products: (Bucket & { product_id: number; sku: string; name: string; main_reason: string })[];
  trend: { day: string; lost_value: number; found_value: number }[];
  largest_losses: { at: string; sku: string; name: string; warehouse: string; location: string; units: number; value: number; reason: string; kind: string; reference: string | null; actor: string }[];
  written_off: { damaged_on_delivery: { units: number; value: number }; scrapped_returns: { units: number; value: number } };
}

const signed = (n: number) => `${n > 0 ? "+" : n < 0 ? "−" : ""}${fmtMoney(Math.abs(n))}`;
const Net = ({ v }: { v: number }) => <b style={{ color: v < 0 ? "var(--critical)" : v > 0 ? "var(--good)" : undefined }}>{signed(v)}</b>;

/** Shrink: stock lost or found by counts, cameras and short picks, in units and money. */
export function ShrinkPage() {
  const { user } = useAuth();
  const [days, setDays] = useState<"7" | "30" | "90">("30");
  const [site, setSite] = useState<number | "">("");
  const qs = `days=${days}${site ? `&warehouse_id=${site}` : ""}`;
  const { data: whs } = useQuery({ queryKey: ["warehouses"], queryFn: () => api<Warehouse[]>("/api/warehouses") });
  const { data: r, error } = useQuery({ queryKey: ["shrink", days, site], queryFn: () => api<Shrink>(`/api/reports/shrink?${qs}`), placeholderData: (p) => p });
  const Csv = ({ what }: { what: string }) => user?.guest ? null : <a className="btn sm no-print" href={`/api/reports/shrink/export?${qs}&what=${what}`}><Download />CSV</a>;
  if (error) return <ErrorBox error={error} />;
  if (!r) return <Spinner />;
  const s = r.summary, w = r.written_off;
  const maxLost = Math.max(1, ...r.by_reason.map((x) => x.lost_value), ...r.by_site.map((x) => x.lost_value));
  return (
    <div className="report">
      <PageHead title="Shrink" subtitle={`Stock lost or found when counts, cameras and short picks corrected the system · last ${r.days} days · at today's cost`}
        actions={<div className="no-print" style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <select className="input" aria-label="Warehouse" value={site} onChange={(e) => setSite(e.target.value ? Number(e.target.value) : "")} style={{ width: "auto" }}>
            <option value="">All warehouses</option>
            {whs?.map((x) => <option key={x.id} value={x.id}>{x.code}</option>)}
          </select>
          <Segmented label="Period" value={days} onChange={setDays} options={[{ value: "7", label: "7 days" }, { value: "30", label: "30 days" }, { value: "90", label: "90 days" }]} />
          <button className="btn primary" onClick={() => window.print()}><Printer />Save as PDF</button>
        </div>} />

      <div className="kpis">
        <Kpi icon={<TrendingDown />} label="Lost" value={fmtMoney(s.lost_value)} sub={`${fmtInt(s.lost_units)} units`} />
        <Kpi icon={<TrendingUp />} label="Found" value={fmtMoney(s.found_value)} sub={`${fmtInt(s.found_units)} units`} />
        <Kpi label="Net shrink" value={<Net v={s.net_value} />}
          sub={s.shrink_pct != null ? `${s.shrink_pct}% of stock value lost · ${fmtInt(s.corrections)} corrections` : `${fmtInt(s.corrections)} corrections`} />
        <Kpi icon={<PackageX />} label="Written off before shelving" value={fmtMoney(s.written_off_value)}
          sub={`${fmtInt(w.damaged_on_delivery.units)} damaged on delivery · ${fmtInt(w.scrapped_returns.units)} returned unit${w.scrapped_returns.units === 1 ? "" : "s"} scrapped`} />
      </div>

      {s.corrections === 0 && <div className="card"><p className="muted" style={{ margin: 0 }}>
        No stock corrections in this period: every count matched. Differences found by <Link to="/counts">stock counts</Link>, shelf cameras or short picks will show up here.</p></div>}

      <div className="card">
        <div className="card-head"><h2>Lost and found over time</h2><span className="hint">per day, at cost</span><div className="right"><Csv what="trend" /></div></div>
        <LineChart labels={r.trend.map((x) => fmtDay(x.day))} height={200}
          series={[{ name: "Lost ($)", color: "var(--critical)", values: r.trend.map((x) => Math.round(x.lost_value)) },
                   { name: "Found ($)", color: "var(--good)", values: r.trend.map((x) => Math.round(x.found_value)) }]} />
      </div>

      <div className="cols">
        <div className="card">
          <div className="card-head"><h2>By reason</h2><div className="right"><Csv what="reasons" /></div></div>
          {r.by_reason.length ? <div className="table-wrap flat"><table className="compact"><thead><tr><th>Reason</th><th>Lost</th><th className="r">Found</th><th className="r">Net</th></tr></thead>
            <tbody>{r.by_reason.map((x) => (
              <tr key={x.reason}><td><b>{x.label}</b> <span className="muted">· {fmtInt(x.corrections)}×</span></td>
                <td className="nowrap"><span className="hbar" style={{ width: "50%" }}><i style={{ width: `${(x.lost_value / maxLost) * 100}%`, background: "var(--critical)" }} /></span> <span className="num">{fmtInt(x.lost_units)} u</span></td>
                <td className="r num">{fmtInt(x.found_units)} u</td><td className="r"><Net v={x.net_value} /></td></tr>
            ))}</tbody></table></div> : <p className="muted">Nothing yet.</p>}
        </div>
        <div className="card">
          <div className="card-head"><h2>By warehouse</h2><div className="right"><Csv what="sites" /></div></div>
          <div className="table-wrap flat"><table className="compact"><thead><tr><th>Site</th><th>Lost</th><th className="r">Net</th></tr></thead>
            <tbody>{r.by_site.map((x) => (
              <tr key={x.warehouse_id}><td><b>{x.warehouse}</b></td>
                <td className="nowrap"><span className="hbar" style={{ width: "50%" }}><i style={{ width: `${(x.lost_value / maxLost) * 100}%`, background: "var(--critical)" }} /></span> <span className="num">{fmtMoney(x.lost_value)}</span></td>
                <td className="r"><Net v={x.net_value} /></td></tr>
            ))}</tbody></table></div>
        </div>
      </div>

      <div className="card">
        <div className="card-head"><h2>Products losing the most</h2><span className="hint">net value, worst first</span><div className="right"><Csv what="products" /></div></div>
        {r.products.length ? <div className="table-wrap flat"><table className="compact"><thead><tr><th>Product</th><th>Main reason</th><th className="r">Lost</th><th className="r">Found</th><th className="r">Net</th></tr></thead>
          <tbody>{r.products.map((p) => (
            <tr key={p.product_id}><td><Link to={`/products/${p.product_id}`}><b>{p.name}</b></Link> <span className="mono muted">{p.sku}</span></td>
              <td>{p.main_reason}</td><td className="r num">{fmtInt(p.lost_units)} u</td><td className="r num">{fmtInt(p.found_units)} u</td><td className="r"><Net v={p.net_value} /></td></tr>
          ))}</tbody></table></div> : <p className="muted">No product lost stock in this period.</p>}
      </div>

      <div className="card">
        <div className="card-head"><h2>Largest single losses</h2><div className="right"><Csv what="losses" /></div></div>
        {r.largest_losses.length ? <div className="table-wrap flat"><table className="compact"><thead><tr><th>When</th><th>Product</th><th>Bin</th><th>Reason</th><th>By</th><th className="r">Units</th><th className="r">Value</th></tr></thead>
          <tbody>{r.largest_losses.map((x, i) => (
            <tr key={i}><td className="nowrap" title={fmtDateTime(x.at)}>{timeAgo(x.at)}</td>
              <td><b>{x.name}</b> <span className="mono muted">{x.sku}</span></td>
              <td className="mono">{x.warehouse} · {x.location}</td><td>{x.reason}{x.reference && <span className="muted"> · {x.reference}</span>}</td>
              <td className="muted">{actorLabel(x.actor)}</td>
              <td className="r num">−{fmtInt(x.units)}</td><td className="r num">{fmtMoney(x.value)}</td></tr>
          ))}</tbody></table></div> : <p className="muted">No losses in this period.</p>}
      </div>
    </div>
  );
}
