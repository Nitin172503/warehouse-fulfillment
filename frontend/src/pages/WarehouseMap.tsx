import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Maximize2, Minus, Plus } from "lucide-react";
import { api } from "../api";
import { useAuth } from "../auth";
import { FloorLegend, FloorMap, type MapMode } from "../components/FloorMap";
import { BinFill, CountModal, TransferModal } from "../components/inventory";
import { Drawer, ErrorBox, PageHead, Pill, Segmented, Spinner } from "../components/ui";
import { fmtCompact, fmtInt, timeAgo } from "../format";
import type { Bin, Floor, Warehouse } from "../types";

interface Pick { id: number; order_id: number; order: string; customer: string; sku: string; qty: number }

/** One site, big: zoom, colour by stock / picks / count age, click a bin to act on it. */
export function WarehouseMapPage() {
  const { id } = useParams();
  const [params, setParams] = useSearchParams();
  const mode = (params.get("mode") as MapMode) || "stock";
  const binId = Number(params.get("bin")) || null;
  const [zoom, setZoom] = useState(1);
  const { data: whs } = useQuery({ queryKey: ["warehouses"], queryFn: () => api<Warehouse[]>("/api/warehouses") });
  const { data: floor, error } = useQuery({ queryKey: ["floor", Number(id)], queryFn: () => api<Floor>(`/api/warehouses/${id}/floor`), refetchInterval: 3_000 });
  const set = (k: string, v: string | null) => { const n = new URLSearchParams(params); v ? n.set(k, v) : n.delete(k); setParams(n, { replace: true }); };
  if (error) return <ErrorBox error={error} />;
  if (!floor) return <Spinner />;
  const w = whs?.find((x) => x.id === floor.id);
  const maxStock = Math.max(1, ...floor.bins.map((b) => b.on_hand));
  const stocked = floor.bins.filter((b) => b.sku);
  const stale = stocked.filter((b) => !b.last_counted_at || Date.now() - new Date(b.last_counted_at).getTime() > 30 * 86_400_000).length;
  return (
    <>
      <Link to="/warehouses" className="back"><ArrowLeft />All warehouses</Link>
      <PageHead title={`${floor.code} floor`} subtitle={w ? `${w.name} · ${w.robots.length} robots · ${fmtCompact(w.units_on_hand)} units` : undefined}
        actions={floor.online ? <Pill level="good">Online</Pill> : <Pill level="critical">Offline</Pill>} />
      <div className="toolbar">
        <Segmented label="Colour bins by" value={mode} onChange={(v) => set("mode", v === "stock" ? null : v)}
          options={[{ value: "stock", label: "Stock level" }, { value: "picks", label: "Picks this week" }, { value: "counted", label: "Last counted" }]} />
        <span className="grow" />
        <div className="zoom" role="group" aria-label="Zoom">
          <button className="btn icon sm" onClick={() => setZoom((z) => Math.max(0.6, +(z - 0.2).toFixed(1)))} aria-label="Zoom out"><Minus /></button>
          <span className="num">{Math.round(zoom * 100)}%</span>
          <button className="btn icon sm" onClick={() => setZoom((z) => Math.min(2.4, +(z + 0.2).toFixed(1)))} aria-label="Zoom in"><Plus /></button>
          <button className="btn icon sm" onClick={() => setZoom(1)} aria-label="Fit to screen"><Maximize2 /></button>
        </div>
      </div>
      <div className="mini-stats four" style={{ marginBottom: 12 }}>
        <div><b className="num">{floor.robots.filter((r) => r.status === "picking").length}/{floor.robots.length}</b><span>robots picking</span></div>
        <div><b className="num">{stocked.length}</b><span>bins in use of {floor.bins.length}</span></div>
        <div><b className="num">{fmtInt(floor.bins.reduce((s, b) => s + b.picks_7d, 0))}</b><span>units picked this week</span></div>
        <div><b className="num">{stale}</b><span>bins not counted in 30 days</span></div>
      </div>
      <div className={`card map-stage${zoom === 1 ? " fit" : ""}`}>
        <div style={{ width: `${zoom * 100}%`, minWidth: "100%" }}>
          <FloorMap floor={floor} maxStock={maxStock} mode={mode} large selected={binId} onBin={(b) => set("bin", String(b.id))} />
        </div>
      </div>
      <FloorLegend mode={mode} />
      <div className="card" style={{ marginTop: 16 }}>
        <div className="card-head"><h2>Robots</h2></div>
        <table className="compact"><thead><tr><th>Robot</th><th>Status</th><th>Order</th><th className="r">Battery</th><th className="r">Stops left</th></tr></thead>
          <tbody>{floor.robots.map((r) => (
            <tr key={r.id}><td className="mono">{r.code}</td>
              <td>{{ picking: <Pill level="info">Picking</Pill>, idle: <Pill level="neutral">Idle</Pill>, charging: <Pill level="warning">Charging</Pill> }[r.status] ?? r.status}</td>
              <td>{r.order ? <Link to={`/orders?q=${r.order}`}>{r.order}</Link> : <span className="muted">—</span>}</td>
              <td className="r">{r.battery}%</td><td className="r">{r.stops.length || <span className="muted">—</span>}</td></tr>
          ))}</tbody></table>
      </div>
      {binId && <BinDrawer locationId={binId} code={floor.bins.find((b) => b.id === binId)?.code ?? ""} site={floor.code} onClose={() => set("bin", null)} />}
    </>
  );
}

function BinDrawer({ locationId, code, site, onClose }: { locationId: number; code: string; site: string; onClose: () => void }) {
  const { can } = useAuth();
  const { data: bins } = useQuery({ queryKey: ["bins", `loc-${locationId}`], queryFn: () => api<Bin[]>(`/api/inventory/bins?location_id=${locationId}`) });
  const { data: picks } = useQuery({ queryKey: ["allocations", locationId], queryFn: () => api<Pick[]>(`/api/allocations?location_id=${locationId}`) });
  const [counting, setCounting] = useState<Bin | null>(null);
  const [moving, setMoving] = useState<Bin | null>(null);
  const first = bins?.[0];
  return (
    <Drawer title={`${site} · ${code}`} onClose={onClose}>
      {!bins ? <Spinner /> : !bins.length ? <p className="muted">This bin is empty.</p> : (
        <>
          {first && <dl className="kv"><dt>Bin fill</dt><dd><BinFill load={first.bin_load} capacity={first.capacity} /></dd>
            <dt>Last counted</dt><dd>{first.last_counted_at ? timeAgo(first.last_counted_at) : "never"}</dd></dl>}
          <h4>In this bin</h4>
          {bins.map((b) => (
            <div key={b.stock_id} className="bin-item">
              <div><Link to={`/inventory/${b.product_id}`}><b>{b.name}</b></Link> <span className="mono muted">{b.sku}</span>
                <div className="muted" style={{ fontSize: 12 }}>{fmtInt(b.on_hand)} on hand · {fmtInt(b.reserved)} promised · {fmtInt(b.available)} free</div></div>
              {can("operator") && <div className="nowrap"><button className="btn sm" onClick={() => setCounting(b)}>Count</button>{" "}
                <button className="btn sm" disabled={!b.available} onClick={() => setMoving(b)}>Move</button></div>}
            </div>
          ))}
        </>
      )}
      <h4>Waiting to be picked</h4>
      {picks?.length ? (
        <table className="compact"><tbody>{picks.map((p) => (
          <tr key={p.id}><td><Link to={`/orders?id=${p.order_id}`}>{p.order}</Link><div className="muted" style={{ fontSize: 12 }}>{p.customer}</div></td>
            <td className="mono">{p.sku}</td><td className="r">{fmtInt(p.qty)}</td></tr>
        ))}</tbody></table>
      ) : <p className="muted">No open picks here.</p>}
      {counting && <CountModal bin={counting} onClose={() => setCounting(null)} />}
      {moving && <TransferModal bin={moving} onClose={() => setMoving(null)} />}
    </Drawer>
  );
}
