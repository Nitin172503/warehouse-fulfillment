import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, Printer } from "lucide-react";
import { api } from "../api";
import { useAuth } from "../auth";
import { LineChart } from "../components/LineChart";
import { ErrorBox, Kpi, PageHead, Segmented, Spinner } from "../components/ui";
import { fmtCompact, fmtDay, fmtDuration, fmtInt, fmtMoney } from "../format";

interface Report {
  days: number; generated_at: string;
  summary: { stock_value: number; stock_value_change: number; orders: number; shipped: number; median_ship_s: number | null; accuracy_pct: number | null; counts: number };
  stock_value: { day: string; value: number }[];
  sites: { warehouse: string; orders: number; shipped: number; median_ship_s: number | null; p95_ship_s: number | null }[];
  accuracy: { day: string; counts: number; pct: number | null }[];
  top_products: { sku: string; name: string; units: number; orders: number; value: number }[];
}

const Csv = ({ days, what, label = "CSV" }: { days: number; what: string; label?: string }) => {
  const { user } = useAuth();
  if (user?.guest) return null; // downloads are for people with an account
  return <a className="btn sm no-print" href={`/api/reports/export?days=${days}&what=${what}`}><Download />{label}</a>;
};

/** Reports for managers: stock value, shipping speed per site, count accuracy, best sellers. */
export function ReportsPage() {
  const [days, setDays] = useState<"7" | "30" | "90">("30");
  const { data: r, error } = useQuery({ queryKey: ["reports", days], queryFn: () => api<Report>(`/api/reports?days=${days}`), placeholderData: (p) => p });
  if (error) return <ErrorBox error={error} />;
  if (!r) return <Spinner />;
  const s = r.summary;
  const maxOrders = Math.max(1, ...r.sites.map((x) => x.orders));
  const maxUnits = Math.max(1, ...r.top_products.map((x) => x.units));
  return (
    <div className="report">
      <PageHead title="Reports" subtitle={`Last ${r.days} days · generated ${new Date(r.generated_at).toLocaleString()}`}
        actions={<div className="no-print" style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <Segmented label="Period" value={days} onChange={setDays} options={[{ value: "7", label: "7 days" }, { value: "30", label: "30 days" }, { value: "90", label: "90 days" }]} />
          <Csv days={r.days} what="summary" label="Summary CSV" />
          <button className="btn primary" onClick={() => window.print()}><Printer />Save as PDF</button>
        </div>} />
      <div className="kpis">
        <Kpi label="Stock value" value={fmtMoney(s.stock_value)} sub={`${s.stock_value_change >= 0 ? "+" : "−"}${fmtMoney(Math.abs(s.stock_value_change))} over the period`} />
        <Kpi label="Orders" value={fmtCompact(s.orders)} title={fmtInt(s.orders)} sub={`${fmtInt(s.shipped)} shipped`} />
        <Kpi label="Typical time to ship" value={fmtDuration(s.median_ship_s)} sub="median, placed → shipped" />
        <Kpi label="Inventory accuracy" value={s.accuracy_pct != null ? `${s.accuracy_pct}%` : "—"} sub={`${fmtInt(s.counts)} counts`} />
      </div>

      <div className="cols">
        <div className="card">
          <div className="card-head"><h2>Stock value</h2><span className="hint">end of each day, at cost</span><div className="right"><Csv days={r.days} what="stock_value" /></div></div>
          <LineChart labels={r.stock_value.map((x) => fmtDay(x.day))} series={[{ name: "Stock value ($)", color: "var(--series-1)", values: r.stock_value.map((x) => Math.round(x.value)) }]} height={220} />
        </div>
        <div className="card">
          <div className="card-head"><h2>Inventory accuracy</h2><span className="hint">% of counts that matched</span><div className="right"><Csv days={r.days} what="accuracy" /></div></div>
          <LineChart labels={r.accuracy.map((x) => fmtDay(x.day))} series={[{ name: "Accuracy (%)", color: "var(--series-3)", values: r.accuracy.map((x) => x.pct) }]} height={220} />
        </div>
      </div>

      <div className="cols">
        <div className="card">
          <div className="card-head"><h2>Orders by warehouse</h2><div className="right"><Csv days={r.days} what="sites" /></div></div>
          <table className="compact"><thead><tr><th>Site</th><th>Orders</th><th className="r">Shipped</th><th className="r">Typical ship time</th><th className="r">95% within</th></tr></thead>
            <tbody>{r.sites.map((x) => (
              <tr key={x.warehouse}><td><b>{x.warehouse}</b></td>
                <td><span className="hbar"><i style={{ width: `${(x.orders / maxOrders) * 100}%` }} /></span> <span className="num">{fmtInt(x.orders)}</span></td>
                <td className="r num">{fmtInt(x.shipped)}</td><td className="r">{fmtDuration(x.median_ship_s)}</td><td className="r">{fmtDuration(x.p95_ship_s)}</td></tr>
            ))}</tbody></table>
        </div>
        <div className="card">
          <div className="card-head"><h2>Top products</h2><span className="hint">by units ordered</span><div className="right"><Csv days={r.days} what="top_products" /></div></div>
          {r.top_products.length ? <table className="compact"><tbody>{r.top_products.map((t, i) => (
            <tr key={t.sku}><td className="muted num">{i + 1}</td><td><b>{t.name}</b> <span className="mono muted">{t.sku}</span></td>
              <td style={{ width: "35%" }}><span className="hbar"><i style={{ width: `${(t.units / maxUnits) * 100}%` }} /></span></td>
              <td className="r num">{fmtInt(t.units)}</td></tr>
          ))}</tbody></table> : <p className="muted">No orders in this period.</p>}
        </div>
      </div>
    </div>
  );
}
