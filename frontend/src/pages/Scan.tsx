import { Suspense, lazy, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Camera, Check, ClipboardCheck, PackageOpen, ScanLine, Truck } from "lucide-react";
import { api, post } from "../api";
import { useToast } from "../components/Toasts";
import { CountModal, invalidateStock } from "../components/inventory";
import { ErrorBox, PageHead, QtyInput, Segmented } from "../components/ui";
import { fmtInt, timeAgo } from "../format";
import type { Bin, PurchaseOrder } from "../types";

// the camera reader is large: load it only when someone taps the camera button
const CameraScanner = lazy(() => import("../components/CameraScanner").then((m) => ({ default: m.CameraScanner })));

type Mode = "count" | "pick" | "receive";
interface Found { type: "bin" | "product"; id: number; label: string }
interface Pick { id: number; order: string; customer: string; sku: string; name: string; location: string; qty: number }

/** Phone-first: scan (or type) a bin or SKU, then count, pick or receive with big buttons.
 * Bluetooth/USB scanners type the code and press Enter, which is all this needs. */
export function ScanPage() {
  const [params, setParams] = useSearchParams();
  const mode = (params.get("mode") as Mode) || "count";
  const [code, setCode] = useState("");
  const [found, setFound] = useState<Found | null>(null);
  const [err, setErr] = useState("");
  const [recent, setRecent] = useState<Found[]>([]);
  const [camera, setCamera] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => { input.current?.focus(); }, [mode, found]);
  const lookup = async (raw: string) => {
    const c = raw.trim();
    if (!c) return;
    setErr("");
    try {
      const r = await api<{ type: string; product_id?: number; location_id?: number; label: string; items?: { product_id: number; label: string }[] }>(
        `/api/inventory/lookup?code=${encodeURIComponent(c)}`);
      const f: Found | null = r.type === "bin" ? { type: "bin", id: r.location_id!, label: r.label }
        : r.type === "product" ? { type: "product", id: r.product_id!, label: r.label }
        : r.items?.length === 1 ? { type: "product", id: r.items[0].product_id, label: r.items[0].label } : null;
      if (!f) { setErr(`Several matches for “${c}”: scan the exact code.`); return; }
      setFound(f); setCode("");
      setRecent((x) => [f, ...x.filter((y) => !(y.type === f.type && y.id === f.id))].slice(0, 5));
    } catch (e) { setErr((e as Error).message); }
  };
  return (
    <div className="scan-page">
      <PageHead title="Scanner" subtitle="Scan a bin or product. Works with a phone keyboard or any barcode scanner." />
      <Segmented label="What are you doing?" value={mode} onChange={(v) => { setParams(v === "count" ? {} : { mode: v }, { replace: true }); setFound(null); }}
        options={[{ value: "count", label: <><ClipboardCheck size={15} /> Count</> }, { value: "pick", label: <><PackageOpen size={15} /> Pick</> }, { value: "receive", label: <><Truck size={15} /> Receive</> }]} />
      {mode !== "receive" && (
        <form className="scan-input" onSubmit={(e) => { e.preventDefault(); lookup(code); }}>
          <ScanLine />
          <input ref={input} value={code} onChange={(e) => setCode(e.target.value)} inputMode="text" autoCapitalize="characters" autoComplete="off"
            placeholder={mode === "pick" ? "Scan the bin you're picking from" : "Scan a bin (NORTH-A1-03) or SKU"} aria-label="Scan or type a code" />
          <button type="button" className="btn icon" onClick={() => setCamera(true)} aria-label="Scan with the camera" title="Scan with the camera"><Camera /></button>
          <button className="btn primary">Go</button>
        </form>
      )}
      {err && <div className="error-box">{err}</div>}
      {camera && <Suspense fallback={<div className="camera-scan"><div className="camera-bar"><span>Starting the camera…</span></div></div>}>
        <CameraScanner onClose={() => setCamera(false)} onCode={(c) => { setCamera(false); lookup(c); }} /></Suspense>}
      {mode === "count" && found && <CountTarget found={found} />}
      {mode === "pick" && found && (found.type === "bin" ? <PickAtBin found={found} onDone={() => setFound(null)} /> : <div className="error-box">For picking, scan the bin label, not the product.</div>)}
      {mode === "receive" && <Receive />}
      {mode !== "receive" && !found && recent.length > 0 && (
        <div className="card"><div className="card-head"><h2>Recent</h2></div>
          <div className="chips">{recent.map((r) => <button key={`${r.type}${r.id}`} className="chip" onClick={() => setFound(r)}>{r.label}</button>)}</div></div>
      )}
    </div>
  );
}

function CountTarget({ found }: { found: Found }) {
  const url = found.type === "bin" ? `/api/inventory/bins?location_id=${found.id}` : `/api/inventory/bins?product_id=${found.id}`;
  const { data: bins, error } = useQuery({ queryKey: ["bins", url], queryFn: () => api<Bin[]>(url) });
  const [counting, setCounting] = useState<Bin | null>(null);
  if (error) return <ErrorBox error={error} />;
  return (
    <div className="card">
      <div className="card-head"><h2>{found.label}</h2><span className="hint">{found.type === "bin" ? "Bin" : "Product"}</span></div>
      {!bins ? <p className="muted">Loading…</p> : !bins.length ? <p className="muted">Nothing stored here.</p> : (
        <div className="scan-list">{bins.map((b) => (
          <button key={b.stock_id} className="scan-row" onClick={() => setCounting(b)}>
            <span><b>{found.type === "bin" ? b.name : `${b.warehouse} · ${b.location}`}</b>
              <span className="muted">{found.type === "bin" ? b.sku : b.name} · counted {b.last_counted_at ? timeAgo(b.last_counted_at) : "never"}</span></span>
            <span className="big-action">Count</span>
          </button>
        ))}</div>
      )}
      {counting && <CountModal bin={counting} onClose={() => setCounting(null)} />}
    </div>
  );
}

function PickAtBin({ found, onDone }: { found: Found; onDone: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const { data: picks } = useQuery({ queryKey: ["allocations", found.id], queryFn: () => api<Pick[]>(`/api/allocations?location_id=${found.id}`) });
  const [qty, setQty] = useState<Record<number, number>>({});
  const confirm = useMutation({
    mutationFn: (p: Pick) => post<{ status: string }>(`/api/allocations/${p.id}/pick`, { picked: qty[p.id] ?? p.qty }),
    onSuccess: (_, p) => {
      invalidateStock(qc); qc.invalidateQueries({ queryKey: ["allocations"] }); qc.invalidateQueries({ queryKey: ["orders"] });
      const got = qty[p.id] ?? p.qty;
      toast(got < p.qty ? "warning" : "good", got < p.qty ? `Short pick recorded: ${got} of ${p.qty}` : `Picked ${p.qty} × ${p.sku}`,
        got < p.qty ? "The rest is being found at another bin or site." : `For ${p.order}`);
      if (picks && picks.length <= 1) onDone();
    },
    onError: (e: Error) => toast("critical", "Couldn't confirm the pick", e.message),
  });
  return (
    <div className="card">
      <div className="card-head"><h2>Pick at {found.label}</h2></div>
      {!picks ? <p className="muted">Loading…</p> : !picks.length ? <p className="muted">Nothing to pick here right now.</p> : (
        <div className="scan-list">{picks.map((p) => (
          <div key={p.id} className="scan-row static">
            <span><b>{p.qty} × {p.name}</b><span className="muted">{p.sku} · {p.order} · {p.customer}</span></span>
            <span className="pick-controls"><QtyInput value={qty[p.id] ?? p.qty} min={0} max={p.qty} onChange={(n) => setQty({ ...qty, [p.id]: n })} />
              <button className="btn primary big" disabled={confirm.isPending} onClick={() => confirm.mutate(p)}><Check />Picked</button></span>
          </div>
        ))}</div>
      )}
      <p className="hint" style={{ fontSize: 12 }}>Found fewer than asked? Lower the number before tapping Picked: the rest is re-routed automatically.</p>
    </div>
  );
}

function Receive() {
  const toast = useToast();
  const qc = useQueryClient();
  const { data, error } = useQuery({ queryKey: ["purchase-orders", "ordered"], queryFn: () => api<{ items: PurchaseOrder[] } | PurchaseOrder[]>("/api/purchase-orders?status=ordered") });
  const pos = Array.isArray(data) ? data : data?.items;
  const receive = useMutation({
    mutationFn: (po: PurchaseOrder) => post(`/api/purchase-orders/${po.id}/receive`, {}),
    onSuccess: (_, po) => { invalidateStock(qc); qc.invalidateQueries({ queryKey: ["purchase-orders"] }); toast("good", `${po.number} received`, `${fmtInt(po.units)} units put away`); },
    onError: (e: Error) => toast("critical", "Couldn't receive", e.message),
  });
  if (error) return <ErrorBox error={error} />;
  return (
    <div className="card">
      <div className="card-head"><h2>Deliveries expected</h2></div>
      {!pos ? <p className="muted">Loading…</p> : !pos.length ? <p className="muted">No deliveries are on the way.</p> : (
        <div className="scan-list">{pos.map((po) => (
          <div key={po.id} className="scan-row static">
            <span><b>{po.number} · {po.warehouse ?? ""}</b><span className="muted">{po.supplier} · {fmtInt(po.units)} units · {po.lines.length} products</span></span>
            <span className="pick-controls"><Link className="btn" to="/purchasing?status=ordered">Partial…</Link>
              <button className="btn primary big" disabled={receive.isPending} onClick={() => receive.mutate(po)}><Check />Received all</button></span>
          </div>
        ))}</div>
      )}
    </div>
  );
}
