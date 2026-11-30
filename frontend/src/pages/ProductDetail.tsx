import { useEffect, useState } from "react";
import { Link, useLocation, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Pencil, ShoppingCart } from "lucide-react";
import { api, patch } from "../api";
import { useAuth } from "../auth";
import { LineChart } from "../components/LineChart";
import { useToast } from "../components/Toasts";
import { BinFill, CountModal, CountStatusPill, TransferModal, reasonLabel } from "../components/inventory";
import { ErrorBox, Kpi, Modal, OrderStatusPill, PageHead, Pill, Spinner } from "../components/ui";
import { actorLabel, fmtDateTime, fmtDay, fmtInt, fmtMoney, timeAgo } from "../format";
import type { Bin, ProductDetail } from "../types";

export function ProductDetailPage() {
  const { id } = useParams();
  const { can } = useAuth();
  const { hash } = useLocation();
  const { data: d, error } = useQuery({ queryKey: ["product-detail", id], queryFn: () => api<ProductDetail>(`/api/products/${id}/detail`) });
  const [counting, setCounting] = useState<Bin | null>(null);
  const [moving, setMoving] = useState<Bin | null>(null);
  const [editing, setEditing] = useState(false);
  useEffect(() => { if (d && hash) document.getElementById(hash.slice(1))?.scrollIntoView({ behavior: "smooth" }); }, [d, hash]);

  if (error) return <ErrorBox error={error} />;
  if (!d) return <Spinner />;
  const p = d.product;
  const status = d.available <= 0 ? <Pill level="critical">Out of stock</Pill>
    : d.days_of_cover != null && d.days_of_cover < p.lead_time_days ? <Pill level="warning">Low</Pill> : <Pill level="good">Healthy</Pill>;
  const below = d.reorder.filter((r) => r.suggested_qty > 0);
  return (
    <>
      <Link to="/inventory" className="back"><ArrowLeft />Inventory</Link>
      <PageHead title={p.name} subtitle={`${p.sku} · ${fmtMoney(p.unit_cost)} per unit${p.is_active ? "" : " · inactive"}`}
        actions={<>{status}{can("operator") && <Link className="btn" to={`/purchasing?new=${p.id}`}><ShoppingCart />Reorder</Link>}</>} />
      <div className="kpis">
        <Kpi label="Available" value={fmtInt(d.available)} sub={`${fmtInt(d.on_hand)} on hand · ${fmtInt(d.reserved)} promised`} />
        <Kpi label="Days of cover" value={d.days_of_cover ?? "—"} sub={`${fmtInt(d.forecast_7d)} expected in 7 days`} />
        <Kpi label="Stock value" value={fmtMoney(d.stock_value)} sub="at unit cost" />
        <Kpi label="On order" value={fmtInt(d.open_pos.reduce((s, x) => s + x.qty, 0))} sub={`${d.open_pos.length} open purchase order${d.open_pos.length === 1 ? "" : "s"}`} />
      </div>

      <div className="cols">
        <div className="card">
          <div className="card-head"><h3>Stock over the last 30 days</h3><span className="muted">all sites, end of day</span></div>
          <LineChart labels={d.history.map((h) => fmtDay(h.day))} series={[{ name: "On hand", color: "var(--series-1)", values: d.history.map((h) => h.on_hand) }]} height={220} />
        </div>
        <div className="card">
          <div className="card-head"><h3>Reorder settings</h3>{can("manager") && <button className="btn sm" onClick={() => setEditing(true)}><Pencil />Edit</button>}</div>
          <dl className="kv">
            <dt>Supplier lead time</dt><dd>{p.lead_time_days} days</dd>
            <dt>Service level</dt><dd>{Math.round(p.service_level * 1000) / 10}% chance of not running out</dd>
            <dt>Lead-time demand</dt><dd>{fmtInt(d.lead_time_demand)} units (safety factor {d.safety_factor})</dd>
          </dl>
          <table className="compact"><thead><tr><th>Site</th><th className="r">Position</th><th className="r">Reorder at</th><th className="r">Suggest</th></tr></thead>
            <tbody>{d.reorder.map((r) => (
              <tr key={r.warehouse_id}><td>{r.warehouse}</td><td className="r">{fmtInt(r.position)}</td><td className="r">{fmtInt(r.reorder_point)}</td>
                <td className="r">{r.suggested_qty ? <b>{fmtInt(r.suggested_qty)}</b> : <span className="muted">—</span>}</td></tr>))}</tbody></table>
          <p className="muted" style={{ fontSize: 12 }}>{below.length ? `Below the reorder point at ${below.map((b) => b.warehouse).join(", ")}. The replenishment agent drafts purchase orders for these.`
            : "Position = available + on order. The agent drafts a purchase order when it falls below the reorder point."}</p>
        </div>
      </div>

      <div className="card" id="bins" style={{ marginBottom: 16 }}>
        <div className="card-head"><h3>Bins</h3><span className="muted">{d.bins.length} bin{d.bins.length === 1 ? "" : "s"}</span></div>
        <div className="table-wrap flat"><table>
          <thead><tr><th>Site · bin</th><th className="r">On hand</th><th className="r">Promised</th><th className="r">Free</th><th>Bin fill</th><th>Last counted</th><th /></tr></thead>
          <tbody>{d.bins.map((b) => (
            <tr key={b.stock_id} style={{ opacity: b.online ? 1 : 0.55 }}>
              <td className="mono nowrap">{b.warehouse} · {b.location}{!b.online && " (offline)"}</td>
              <td className="r">{fmtInt(b.on_hand)}</td><td className="r">{b.reserved ? fmtInt(b.reserved) : <span className="muted">—</span>}</td><td className="r">{fmtInt(b.available)}</td>
              <td className="nowrap"><BinFill load={b.bin_load} capacity={b.capacity} /></td>
              <td className="nowrap" title={fmtDateTime(b.last_counted_at)}>{b.last_counted_at ? timeAgo(b.last_counted_at) : <span className="muted">never</span>}</td>
              <td className="r nowrap">{can("operator") && <><button className="btn sm" onClick={() => setCounting(b)}>Count</button>{" "}
                <button className="btn sm" disabled={!b.available} onClick={() => setMoving(b)}>Move</button></>}</td>
            </tr>))}</tbody></table></div>
      </div>

      <div className="cols">
        <div className="card">
          <div className="card-head"><h3>Recent movements</h3><Link to={`/inventory?tab=movements&product=${p.id}`}>All movements</Link></div>
          <div className="table-wrap flat"><table className="compact">
            <tbody>{d.movements.length ? d.movements.map((m) => (
              <tr key={m.id}><td className="nowrap" title={fmtDateTime(m.created_at)}>{timeAgo(m.created_at)}</td><td className="nowrap">{m.warehouse} · {m.location}</td>
                <td className="r num" style={{ color: m.delta > 0 ? "var(--good)" : undefined }}><b>{m.delta > 0 ? "+" : ""}{fmtInt(m.delta)}</b></td>
                <td>{m.kind}{m.reason && ` · ${reasonLabel(m.reason)}`}<div className="muted" style={{ fontSize: 12 }}>{m.reference ?? ""} {actorLabel(m.actor)}</div></td></tr>
            )) : <tr className="empty-row"><td>No movements yet.</td></tr>}</tbody></table></div>
        </div>
        <div className="stack">
          <div className="card">
            <div className="card-head"><h3>Promised to orders</h3><span className="muted">{fmtInt(d.reserved)} units</span></div>
            {d.open_orders.length ? <table className="compact"><tbody>{d.open_orders.slice(0, 8).map((o, i) => (
              <tr key={i}><td><Link to={`/orders?id=${o.order_id}`}>{o.number}</Link><div className="muted" style={{ fontSize: 12 }}>{o.customer}</div></td>
                <td className="nowrap">{o.warehouse} · {o.location}</td><td className="r">{fmtInt(o.qty)}</td><td><OrderStatusPill status={o.status} /></td></tr>))}</tbody></table>
              : <p className="muted">No open orders need this product.</p>}
          </div>
          <div className="card">
            <div className="card-head"><h3>Counts</h3><Link to="/counts?tab=history">All counts</Link></div>
            {d.counts.length ? <table className="compact"><tbody>{d.counts.slice(0, 6).map((c) => (
              <tr key={c.id}><td className="nowrap">{c.warehouse} · {c.location}</td><td><CountStatusPill c={c} /></td>
                <td className="muted nowrap">{c.counted_at ? timeAgo(c.counted_at) : c.due_date ? `due ${fmtDay(c.due_date)}` : ""}</td></tr>))}</tbody></table>
              : <p className="muted">Not counted yet.</p>}
          </div>
        </div>
      </div>
      {counting && <CountModal bin={counting} onClose={() => setCounting(null)} />}
      {moving && <TransferModal bin={moving} onClose={() => setMoving(null)} />}
      {editing && <ReorderSettings detail={d} onClose={() => setEditing(false)} />}
    </>
  );
}

function ReorderSettings({ detail, onClose }: { detail: ProductDetail; onClose: () => void }) {
  const p = detail.product;
  const qc = useQueryClient();
  const toast = useToast();
  const [lead, setLead] = useState(String(p.lead_time_days));
  const [sl, setSl] = useState(String(Math.round(p.service_level * 1000) / 10));
  const [cost, setCost] = useState(String(p.unit_cost));
  const leadN = parseInt(lead, 10), slN = parseFloat(sl), costN = parseFloat(cost);
  const invalid = !(leadN >= 0 && leadN <= 180) ? "Lead time must be 0–180 days." : !(slN >= 50 && slN <= 99.9) ? "Service level must be between 50% and 99.9%."
    : !(costN >= 0) ? "Unit cost can't be negative." : null;
  const save = useMutation({
    mutationFn: () => patch(`/api/products/${p.id}`, { lead_time_days: leadN, service_level: slN / 100, unit_cost: costN }),
    onSuccess: () => { for (const k of ["product-detail", "inventory", "products", "suggestions"]) qc.invalidateQueries({ queryKey: [k] }); toast("good", "Reorder settings saved"); onClose(); },
    onError: (e: Error) => toast("critical", "Couldn't save", e.message),
  });
  return (
    <Modal title={`Reorder settings · ${p.sku}`} subtitle="These drive the reorder point and the replenishment agent's purchase orders." onClose={onClose} width={460}
      footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={!!invalid || save.isPending} onClick={() => save.mutate()}>Save</button></>}>
      <div className="field"><label htmlFor="lt">Supplier lead time (days)</label><input id="lt" className="input num" type="number" min={0} max={180} value={lead} onChange={(e) => setLead(e.target.value)} /></div>
      <div className="field"><label htmlFor="sl">Service level (%)</label><input id="sl" className="input num" type="number" min={50} max={99.9} step={0.5} value={sl} onChange={(e) => setSl(e.target.value)} />
        <p className="hint">Higher keeps more safety stock. 95% is typical; 99% roughly doubles the safety stock of 90%.</p></div>
      <div className="field"><label htmlFor="uc">Unit cost ($)</label><input id="uc" className="input num" type="number" min={0} step={0.01} value={cost} onChange={(e) => setCost(e.target.value)} /></div>
      {invalid && <p className="form-err">{invalid}</p>}
    </Modal>
  );
}
