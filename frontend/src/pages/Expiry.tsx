import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarClock, CalendarX2, PackageMinus, Search, Tags } from "lucide-react";
import { api, post } from "../api";
import { useAuth } from "../auth";
import { useToast } from "../components/Toasts";
import { invalidateStock } from "../components/inventory";
import { ErrorBox, Kpi, Modal, PageHead, Pill, Segmented, Spinner } from "../components/ui";
import { fmtDay, fmtInt, fmtMoney } from "../format";
import type { Level } from "../components/ui";
import type { Lot, LotList, Warehouse } from "../types";

type View = "attention" | "expired" | "soon" | "all";

function ExpiryPill({ lot }: { lot: Lot }) {
  const d = lot.days_left;
  const [level, text]: [Level, string] = lot.status === "expired" ? ["critical", `expired ${-d!} d ago`]
    : lot.status === "soon" ? ["warning", d === 0 ? "expires today" : `in ${d} d`]
    : lot.status === "no_date" ? ["neutral", "no date"] : ["good", `in ${d} d`];
  return <Pill level={level}>{text}</Pill>;
}

/** Lots on the shelf by expiry date, and writing off what's expired. */
export function ExpiryPage() {
  const [params, setParams] = useSearchParams();
  const view = (params.get("status") as View) || "attention";
  const [site, setSite] = useState<number | "">("");
  const [q, setQ] = useState("");
  const { can } = useAuth();
  const { data: whs } = useQuery({ queryKey: ["warehouses"], queryFn: () => api<Warehouse[]>("/api/warehouses") });
  const qs = new URLSearchParams({ status: view, ...(site ? { warehouse_id: String(site) } : {}), ...(q.trim() ? { q: q.trim() } : {}) });
  const { data, error } = useQuery({ queryKey: ["lots", view, site, q.trim()], queryFn: () => api<LotList>(`/api/lots?${qs}`), placeholderData: (p) => p });
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [confirming, setConfirming] = useState(false);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Spinner />;
  const s = data.summary;
  const expiredHere = data.items.filter((l) => l.status === "expired");
  const chosen = expiredHere.filter((l) => picked.has(l.id));
  const toggle = (id: number) => setPicked((p) => { const n = new Set(p); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const allPicked = expiredHere.length > 0 && chosen.length === expiredHere.length;

  return (
    <>
      <PageHead title="Expiry dates" subtitle={`Lots on the shelf by expiry date. Orders always take the soonest-expiring stock first and never expired stock.`}
        actions={can("manager") && chosen.length > 0 && <button className="btn primary" onClick={() => setConfirming(true)}>
          <PackageMinus />Write off {chosen.length} expired lot{chosen.length === 1 ? "" : "s"}</button>} />

      <div className="kpis">
        <Kpi icon={<CalendarX2 />} label="Expired, still on the shelf" value={fmtInt(s.expired.units)} sub={s.expired.lots ? `${s.expired.lots} lot${s.expired.lots === 1 ? "" : "s"} · ${fmtMoney(s.expired.value)}` : "nothing expired"} href="/expiry?status=expired" />
        <Kpi icon={<CalendarClock />} label={`Expiring within ${data.warning_days} days`} value={fmtInt(s.soon.units)} sub={s.soon.lots ? `${s.soon.lots} lot${s.soon.lots === 1 ? "" : "s"} · ${fmtMoney(s.soon.value)}` : "nothing soon"} href="/expiry?status=soon" />
        <Kpi icon={<Tags />} label="Products tracking expiry" value={fmtInt(data.tracked_products)} sub={<Link to="/products">Turn it on per product</Link>} />
        <Kpi label="Units without a date" value={fmtInt(data.units_without_lot)} sub="stock of tracked products from before tracking began" />
      </div>

      {data.tracked_products === 0 && <div className="card"><p style={{ margin: 0 }}>
        No product tracks expiry dates yet. Open <Link to="/products">Products</Link>, edit a product and turn on <b>Track expiry dates</b>.
        From then on, receiving it asks for the lot and expiry date on the label.</p></div>}

      <div className="toolbar">
        <Segmented label="Show" value={view} onChange={(v) => { setPicked(new Set()); setParams(v === "attention" ? {} : { status: v }, { replace: true }); }}
          options={[{ value: "attention", label: "Needs attention" }, { value: "expired", label: `Expired${s.expired.lots ? ` (${s.expired.lots})` : ""}` },
                    { value: "soon", label: `Expiring soon${s.soon.lots ? ` (${s.soon.lots})` : ""}` }, { value: "all", label: "All lots" }]} />
        <select className="input" aria-label="Warehouse" value={site} onChange={(e) => setSite(e.target.value ? Number(e.target.value) : "")} style={{ width: "auto" }}>
          <option value="">All warehouses</option>{whs?.map((w) => <option key={w.id} value={w.id}>{w.code}</option>)}
        </select>
        <div className="input-icon" style={{ flex: "1 1 200px" }}><Search /><input className="input" placeholder="Product, lot or bin" value={q} onChange={(e) => setQ(e.target.value)} /></div>
      </div>

      <div className="table-wrap"><table>
        <thead><tr>
          {can("manager") && <th style={{ width: 32 }}>{expiredHere.length > 0 && <input type="checkbox" aria-label="Select all expired lots" checked={allPicked}
            onChange={() => setPicked(allPicked ? new Set() : new Set(expiredHere.map((l) => l.id)))} />}</th>}
          <th>Product</th><th>Lot</th><th>Where</th><th>Expires</th><th className="r">Units</th><th className="r">Value</th></tr></thead>
        <tbody>{data.items.length ? data.items.map((l) => (
          <tr key={l.id} className={l.status === "expired" ? "row-critical" : undefined}>
            {can("manager") && <td>{l.status === "expired" && <input type="checkbox" aria-label={`Select lot ${l.lot_code}`} checked={picked.has(l.id)} onChange={() => toggle(l.id)} />}</td>}
            <td><Link to={`/inventory/${l.product_id}`}><b>{l.name}</b></Link> <span className="mono muted">{l.sku}</span></td>
            <td className="mono">{l.lot_code}</td>
            <td className="mono nowrap">{l.warehouse} · {l.location}</td>
            <td className="nowrap">{l.expiry_date ? fmtDay(l.expiry_date) : "—"} <ExpiryPill lot={l} /></td>
            <td className="r num">{fmtInt(l.qty)}</td><td className="r num">{fmtMoney(l.value)}</td></tr>
        )) : <tr className="empty-row"><td colSpan={can("manager") ? 7 : 6}>
          {view === "expired" ? "Nothing has expired." : view === "soon" ? `Nothing expires in the next ${data.warning_days} days.` : view === "attention" ? "Nothing needs attention: no lot is expired or expiring soon." : "No lots on the shelf."}</td></tr>}
        </tbody></table></div>

      {confirming && <WriteOff lots={chosen} onClose={() => setConfirming(false)} onDone={() => { setPicked(new Set()); setConfirming(false); }} />}
    </>
  );
}

function WriteOff({ lots, onClose, onDone }: { lots: Lot[]; onClose: () => void; onDone: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [note, setNote] = useState("");
  const units = lots.reduce((n, l) => n + l.qty, 0), value = lots.reduce((n, l) => n + l.value, 0);
  const go = useMutation({
    mutationFn: () => post<{ units: number; value: number }>("/api/lots/write-off", { lot_ids: lots.map((l) => l.id), note: note.trim() || null }),
    onSuccess: (r) => { invalidateStock(qc); qc.invalidateQueries({ queryKey: ["lots"] }); toast("good", `${fmtInt(r.units)} expired units written off`, `${fmtMoney(r.value)} at cost · shows in the Shrink report as Expired`); onDone(); },
    onError: (e: Error) => toast("critical", "Couldn't write them off", e.message),
  });
  return (
    <Modal title="Write off expired stock" subtitle={`${lots.length} lot${lots.length === 1 ? "" : "s"} · ${fmtInt(units)} units · ${fmtMoney(value)} at cost`} onClose={onClose} width={460}
      footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={go.isPending} onClick={() => go.mutate()}><PackageMinus />Write off {fmtInt(units)} units</button></>}>
      <p style={{ marginTop: 0 }}>Take these units off the shelf first. Writing them off lowers stock, records them as <b>Expired</b> in the
        stock history and the Shrink report, and re-plans any order that was waiting for them.</p>
      <ul className="muted" style={{ fontSize: 13, paddingLeft: 18 }}>{lots.slice(0, 6).map((l) => <li key={l.id}>{l.sku} lot <span className="mono">{l.lot_code}</span> in {l.warehouse} · {l.location}: {fmtInt(l.qty)}</li>)}
        {lots.length > 6 && <li>and {lots.length - 6} more</li>}</ul>
      <div className="field"><label htmlFor="wo-note">Note (optional)</label><input id="wo-note" className="input" maxLength={255} placeholder="e.g. sent to disposal" value={note} onChange={(e) => setNote(e.target.value)} /></div>
    </Modal>
  );
}
