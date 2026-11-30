import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { api, post } from "../api";
import { useAuth } from "../auth";
import { LineChart } from "../components/LineChart";
import { useToast } from "../components/Toasts";
import { Kpi, PageHead, Pill, Spinner } from "../components/ui";
import { fmtDay, fmtInt, timeAgo } from "../format";
import type { Product } from "../types";

interface ForecastResp {
  product: { id: number; sku: string; name: string; lead_time_days: number };
  history: { day: string; qty: number }[];
  forecast: { day: string; qty: number; sigma: number }[];
  generated_at: string | null;
  backtest_7d: { wape_model: number; wape_seasonal_naive: number } | null;
}
interface Suggestion { warehouse: string; product_id: number; sku: string; name: string; share: number; reorder_point: number; position: number; suggested_qty: number }

export function ForecastingPage() {
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const { data: products } = useQuery({ queryKey: ["products"], queryFn: () => api<Product[]>("/api/products") });
  const productId = Number(params.get("product")) || products?.[0]?.id;
  const { data: fc } = useQuery({ queryKey: ["forecast", productId], enabled: !!productId, queryFn: () => api<ForecastResp>(`/api/forecast/${productId}?history_days=42`) });
  const { data: sugg } = useQuery({ queryKey: ["suggestions"], queryFn: () => api<Suggestion[]>("/api/forecast/suggestions") });
  const run = useMutation({
    mutationFn: () => post<{ wape_model: number | null; purchase_orders_drafted: string[] }>("/api/forecast/run"),
    onSuccess: (r) => { qc.invalidateQueries(); toast("good", "Forecast refreshed",
      r.purchase_orders_drafted.length ? `The agent drafted ${r.purchase_orders_drafted.join(", ")} for approval.` : "Every site is above its reorder point; no purchase orders needed."); },
    onError: (e: Error) => toast("critical", "Forecast failed", e.message),
  });

  if (!products) return <Spinner />;
  const h = fc?.history ?? [], f = fc?.forecast.slice(0, 28) ?? [];
  const n = h.length, z = 1.96;
  const labels = [...h.map((d) => fmtDay(d.day)), ...f.map((d) => fmtDay(d.day))];
  const actual = [...h.map((d) => d.qty), ...f.map(() => null)];
  const pred = [...h.map((d, i) => (i === n - 1 ? d.qty : null)), ...f.map((d) => d.qty)];
  const lo = pred.map((v, i) => (i < n - 1 || v == null ? null : i === n - 1 ? v : Math.max(0, v - z * f[i - n].sigma)));
  const hi = pred.map((v, i) => (i < n - 1 || v == null ? null : i === n - 1 ? v : v + z * f[i - n].sigma));
  const next7 = f.slice(0, 7).reduce((s, d) => s + d.qty, 0);
  const rows = (sugg ?? []).filter((s) => s.product_id === productId);

  return (
    <>
      <PageHead title="Forecasting" subtitle="Daily demand per product, forecast with a machine-learning model that learns trend and weekly patterns."
        actions={can("manager") && <button className="btn" disabled={run.isPending} onClick={() => run.mutate()}><RefreshCw />{run.isPending ? "Running…" : "Refresh forecast now"}</button>} />
      <div className="toolbar">
        <label className="field" style={{ margin: 0, minWidth: 280 }}><span className="sr-only">Product</span>
          <select className="input" value={productId} onChange={(e) => setParams({ product: e.target.value }, { replace: true })}>
            {products.map((p) => <option key={p.id} value={p.id}>{p.name} ({p.sku})</option>)}</select></label>
        {fc?.generated_at && <span className="muted">Model updated {timeAgo(fc.generated_at)}. It runs nightly.</span>}
      </div>
      <div className="kpis">
        <Kpi label="Expected next 7 days" value={fmtInt(next7)} sub="units, all sites" />
        <Kpi label="Supplier lead time" value={`${fc?.product.lead_time_days ?? "–"} d`} sub="how far ahead to reorder" />
        <Kpi label="Model error (last 7 d)" value={fc?.backtest_7d ? `${Math.round(fc.backtest_7d.wape_model * 100)}%` : "–"}
          sub={fc?.backtest_7d ? `vs ${Math.round(fc.backtest_7d.wape_seasonal_naive * 100)}% for "same as last week"` : "needs 4 weeks of history"} />
        <Kpi label="Sites to restock" value={rows.filter((r) => r.suggested_qty > 0).length} sub="below reorder point" />
      </div>
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-head"><h2>{fc?.product.name ?? "…"}: units per day</h2>
          <div className="right legend"><span className="ln" style={{ "--c": "var(--series-1)" } as React.CSSProperties}>Actual</span>
            <span className="ln dash" style={{ "--c": "var(--series-1)" } as React.CSSProperties}>Forecast</span>
            <span><span className="sw" style={{ background: "color-mix(in srgb, var(--series-1) 25%, transparent)" }} />95% range</span></div></div>
        {fc ? <LineChart height={300} labels={labels} splitAt={n - 1} band={{ lo, hi }} series={[
          { name: "Actual", color: "var(--series-1)", values: actual }, { name: "Forecast", color: "var(--series-1)", values: pred, dash: true }]} /> : <div className="spinner" />}
      </div>
      <div className="card">
        <div className="card-head"><h2>Reorder check</h2><span className="hint">reorder point = demand over the lead time + safety stock (95% service level), split by each site's share of orders</span></div>
        <table><thead><tr><th>Site</th><th className="r">Share of demand</th><th className="r">Stock position</th><th className="r">Reorder point</th><th className="r">Suggested order</th><th>Status</th></tr></thead>
          <tbody>{rows.map((r) => (
            <tr key={r.warehouse}><td>{r.warehouse}</td><td className="r">{Math.round(r.share * 100)}%</td><td className="r">{fmtInt(r.position)}</td><td className="r">{fmtInt(r.reorder_point)}</td>
              <td className="r">{r.suggested_qty ? fmtInt(r.suggested_qty) : <span className="muted">—</span>}</td>
              <td>{r.suggested_qty ? <Pill level="warning">Reorder</Pill> : <Pill level="good">OK</Pill>}</td></tr>
          ))}</tbody></table>
        <p className="muted" style={{ fontSize: 12, marginBottom: 0 }}>Stock position = available + already on order. The replenishment agent drafts purchase orders for anything marked Reorder.</p>
      </div>
    </>
  );
}
