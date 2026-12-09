import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { PackageCheck, Plus, Search, X } from "lucide-react";
import { api, post } from "../api";
import { useAuth } from "../auth";
import { useToast } from "../components/Toasts";
import { Drawer, ErrorBox, Modal, PageHead, Pill, QtyInput, Segmented, type Level } from "../components/ui";
import { fmtDateTime, fmtInt, timeAgo } from "../format";
import type { OrderSummary, PutAway, ReturnOrder, ReturnReason, Returnable } from "../types";

const REASONS: Record<ReturnReason, string> = {
  damaged: "Arrived damaged", wrong_item: "Wrong item sent", not_needed: "No longer needed", late: "Arrived too late", other: "Other",
};
const STATUS: Record<ReturnOrder["status"], [Level, string]> = {
  open: ["warning", "Waiting for parcel"], received: ["good", "Received"], cancelled: ["neutral", "Cancelled"],
};

export function ReturnsPage() {
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "open";
  const fromOrder = Number(params.get("order")) || undefined;  // ?order=<id> from an order's drawer
  const [picked, setPicked] = useState<ReturnOrder | null>(null);  // kept so the drawer survives the return leaving this filter
  const [creating, setCreating] = useState(params.has("order"));
  const { data, error } = useQuery({ queryKey: ["returns", status],
    queryFn: () => api<{ items: ReturnOrder[]; counts: Record<string, number> }>(`/api/returns${status !== "all" ? `?status=${status}` : ""}`) });
  const open = picked && (data?.items.find((r) => r.id === picked.id) ?? picked);
  const n = (s: string) => data?.counts[s] ?? 0;

  return (
    <>
      <PageHead title="Returns" subtitle="Items customers send back. Open a return when the customer asks, then check the parcel in: each unit goes back on a shelf or is scrapped."
        actions={can("operator") && <button className="btn primary" onClick={() => setCreating(true)}><Plus />New return</button>} />
      <div className="toolbar">
        <Segmented label="Status" value={status} onChange={(v) => setParams(v === "open" ? {} : { status: v }, { replace: true })}
          options={[{ value: "open", label: <>Waiting {n("open") ? <span className="num muted">{n("open")}</span> : null}</> },
            { value: "received", label: "Received" }, { value: "cancelled", label: "Cancelled" }, { value: "all", label: "All" }]} />
      </div>
      <ErrorBox error={error} />
      <div className="table-wrap"><table>
        <thead><tr><th>Return</th><th>Status</th><th>Order</th><th>Customer</th><th>Reason</th><th>Items</th><th className="r">Units</th><th>Back to</th><th className="r">Opened</th></tr></thead>
        <tbody>{data?.items.length ? data.items.map((r) => (
          <tr key={r.id} className="click" onClick={() => setPicked(r)} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && setPicked(r)}>
            <td className="mono nowrap">{r.number}</td><td><Pill level={STATUS[r.status][0]}>{STATUS[r.status][1]}</Pill></td>
            <td className="mono nowrap">{r.order}</td><td>{r.customer}</td><td>{REASONS[r.reason]}</td>
            <td>{r.lines.slice(0, 3).map((l) => l.sku).join(", ")}{r.lines.length > 3 && ` +${r.lines.length - 3}`}</td>
            <td className="r">{fmtInt(r.units)}</td><td>{r.warehouse}</td><td className="r">{timeAgo(r.created_at)}</td></tr>
        )) : <tr className="empty-row"><td colSpan={9}>{data ? (status === "open" ? "No returns waiting. Start one from a shipped order or with New return." : "No returns here.") : "Loading…"}</td></tr>}</tbody>
      </table></div>
      {open && <ReturnDrawer key={open.id} ret={open} onClose={() => setPicked(null)} />}
      {creating && <NewReturn orderId={fromOrder} onClose={() => { setCreating(false); if (params.has("order")) { const p = new URLSearchParams(params); p.delete("order"); setParams(p, { replace: true }); } }}
        onCreated={(r) => { setParams({}, { replace: true }); setPicked(r); }} />}
    </>
  );
}

function ReturnDrawer({ ret, onClose }: { ret: ReturnOrder; onClose: () => void }) {
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [restock, setRestock] = useState<Record<number, number>>(() => Object.fromEntries(ret.lines.map((l) => [l.id, ret.reason === "damaged" ? 0 : l.qty])));
  const [done, setDone] = useState<PutAway[] | null>(null);
  const receive = useMutation({
    mutationFn: () => post<ReturnOrder & { restocked: number; scrapped: number; put_away: PutAway[] }>(`/api/returns/${ret.id}/receive`,
      { lines: Object.fromEntries(ret.lines.map((l) => [l.id, { restock: restock[l.id] ?? 0, scrap: l.qty - (restock[l.id] ?? 0) }])) }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["returns"] });
      toast("good", `${ret.number} checked in`, `${r.restocked} back on the shelves, ${r.scrapped} scrapped.`); setDone(r.put_away); },
    onError: (e: Error) => toast("critical", "Couldn't check it in", e.message),
  });
  const cancel = useMutation({
    mutationFn: () => post(`/api/returns/${ret.id}/cancel`, {}),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["returns"] }); toast("good", `${ret.number} cancelled`); onClose(); },
    onError: (e: Error) => toast("critical", "Couldn't cancel it", e.message),
  });

  if (done) return (
    <Drawer title={ret.number} badge={<Pill level="good">Checked in</Pill>} onClose={onClose} footer={<button className="btn primary" onClick={onClose}>Done</button>}>
      {done.length ? <>
        <p className="secondary">Put the restocked items on these shelves:</p>
        <table><thead><tr><th>Product</th><th>Bin</th><th className="r">Units</th></tr></thead>
          <tbody>{done.map((p, i) => <tr key={i}><td>{p.name} <span className="mono muted">{p.sku}</span></td><td className="mono">{p.location}</td><td className="r">{fmtInt(p.qty)}</td></tr>)}</tbody></table>
      </> : <p className="secondary">Everything was scrapped, so there's nothing to put away.</p>}
    </Drawer>
  );

  const scrapTotal = ret.lines.reduce((n, l) => n + l.qty - (restock[l.id] ?? 0), 0);
  return (
    <Drawer title={ret.number} badge={<Pill level={STATUS[ret.status][0]}>{STATUS[ret.status][1]}</Pill>} onClose={onClose}
      footer={ret.status === "open" && can("operator") && <>
        <button className="btn primary" disabled={receive.isPending} onClick={() => receive.mutate()}><PackageCheck />Check in parcel</button>
        <button className="btn danger" disabled={cancel.isPending} onClick={() => confirm(`Cancel ${ret.number}? The customer can still open a new return later.`) && cancel.mutate()}><X />Cancel return</button>
      </>}>
      <dl className="kv">
        <dt>Order</dt><dd><Link to={`/orders?id=${ret.order_id}`}>{ret.order}</Link></dd>
        <dt>Customer</dt><dd>{ret.customer}</dd>
        <dt>Reason</dt><dd>{REASONS[ret.reason]}</dd>
        {ret.note && <><dt>Note</dt><dd>{ret.note}</dd></>}
        <dt>Back to</dt><dd>{ret.warehouse}</dd>
        <dt>Opened</dt><dd>{fmtDateTime(ret.created_at)}</dd>
        {ret.received_at && <><dt>Received</dt><dd>{fmtDateTime(ret.received_at)}</dd></>}
      </dl>
      <h4>Items</h4>
      {ret.status === "open" && <p className="muted" style={{ fontSize: 12, marginTop: 0 }}>Check each item when the parcel arrives. Anything not restocked is scrapped.</p>}
      <table><thead><tr><th>Product</th><th className="r">Coming back</th>{ret.status === "open" ? <><th className="r">Restock</th><th className="r">Scrap</th></> : ret.status === "received" ? <><th className="r">Restocked</th><th className="r">Scrapped</th></> : null}</tr></thead>
        <tbody>{ret.lines.map((l) => (
          <tr key={l.id}><td>{l.name} <span className="mono muted">{l.sku}</span></td><td className="r">{fmtInt(l.qty)}</td>
            {ret.status === "open" && <><td className="r" style={{ width: 120 }}><QtyInput min={0} max={l.qty} value={restock[l.id] ?? 0} onChange={(v) => setRestock({ ...restock, [l.id]: v })} /></td>
              <td className="r">{fmtInt(l.qty - (restock[l.id] ?? 0))}</td></>}
            {ret.status === "received" && <><td className="r">{fmtInt(l.restocked_qty)}</td><td className="r">{l.scrapped_qty ? <Pill level="warning">{l.scrapped_qty}</Pill> : "0"}</td></>}</tr>
        ))}</tbody></table>
      {ret.status === "open" && scrapTotal > 0 && <p className="muted" style={{ fontSize: 12 }}>{scrapTotal} unit{scrapTotal === 1 ? "" : "s"} will be scrapped and won't go back into stock.</p>}
    </Drawer>
  );
}

function NewReturn({ orderId, onClose, onCreated }: { orderId?: number; onClose: () => void; onCreated: (r: ReturnOrder) => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [picked, setPicked] = useState<number | undefined>(orderId);
  const [search, setSearch] = useState("");
  const [qty, setQty] = useState<Record<number, number>>({});
  const [reason, setReason] = useState<ReturnReason>("not_needed");
  const [note, setNote] = useState("");
  const [err, setErr] = useState("");
  const { data: found } = useQuery({ enabled: !picked && search.trim().length >= 2, queryKey: ["orders", "shipped-search", search],
    queryFn: () => api<{ items: OrderSummary[] }>(`/api/orders?status=shipped&limit=8&q=${encodeURIComponent(search.trim())}`) });
  const { data: info } = useQuery({ enabled: !!picked, queryKey: ["returnable", picked], queryFn: () => api<Returnable>(`/api/returns/returnable/${picked}`) });
  const lines = (info?.lines ?? []).filter((l) => l.returnable > 0);
  const chosen = lines.map((l) => ({ product_id: l.product_id, qty: qty[l.product_id] ?? 0 })).filter((l) => l.qty > 0);
  const save = useMutation({
    mutationFn: () => post<ReturnOrder>("/api/returns", { order_id: picked, lines: chosen, reason, note: note.trim() || null }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["returns"] }); toast("good", `${r.number} opened`, `Check it in here when the parcel arrives at ${r.warehouse}.`); onCreated(r); onClose(); },
    onError: (e: Error) => setErr(e.message),
  });

  return (
    <Modal title="New return" subtitle="For an order that has shipped. Stock only changes once you check the parcel in." onClose={onClose} width={560}
      footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={save.isPending || !chosen.length} onClick={() => save.mutate()}>Open return</button></>}>
      {!picked ? <>
        <div className="field"><label htmlFor="ord">Shipped order</label>
          <div className="input-icon"><Search /><input id="ord" className="input" placeholder="Order number, customer or SKU" value={search} onChange={(e) => setSearch(e.target.value)} /></div></div>
        <div className="pick-list">{found?.items.map((o) => (
          <button key={o.id} type="button" className="pick-row" onClick={() => setPicked(o.id)}>
            <span className="mono">{o.number}</span><span>{o.customer}</span><span className="muted">{timeAgo(o.shipped_at ?? o.created_at)}</span></button>
        ))}{found && !found.items.length && <p className="muted">No shipped orders match.</p>}
        {search.trim().length < 2 && <p className="muted" style={{ fontSize: 12 }}>Type at least two characters.</p>}</div>
      </> : info && <>
        <dl className="kv">
          <dt>Order</dt><dd><span className="mono">{info.order}</span> · {info.customer} {!orderId && <button className="btn ghost sm" onClick={() => { setPicked(undefined); setQty({}); }}>Change</button>}</dd>
          <dt>Comes back to</dt><dd>{info.warehouse ?? "—"}</dd>
        </dl>
        {info.status !== "shipped" ? <p className="form-err">{info.order} hasn't shipped yet, so there's nothing to return.</p>
          : !lines.length ? <p className="secondary">Everything on {info.order} is already on a return.</p>
          : <table><thead><tr><th>Product</th><th className="r">Shipped</th><th className="r">Returning</th></tr></thead>
            <tbody>{lines.map((l) => (
              <tr key={l.product_id}><td>{l.name} <span className="mono muted">{l.sku}</span>{l.returned > 0 && <div className="muted" style={{ fontSize: 12 }}>{l.returned} already on a return</div>}</td>
                <td className="r">{fmtInt(l.shipped)}</td>
                <td className="r" style={{ width: 120 }}><QtyInput min={0} max={l.returnable} value={qty[l.product_id] ?? 0} onChange={(v) => setQty({ ...qty, [l.product_id]: v })} /></td></tr>
            ))}</tbody></table>}
        <div className="grid-2" style={{ marginTop: 12 }}>
          <div className="field"><label htmlFor="why">Reason</label>
            <select id="why" className="input" value={reason} onChange={(e) => setReason(e.target.value as ReturnReason)}>
              {Object.entries(REASONS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></div>
          <div className="field"><label htmlFor="note">Note (optional)</label><input id="note" className="input" maxLength={255} value={note} onChange={(e) => setNote(e.target.value)} /></div>
        </div>
      </>}
      <div className="form-err">{err}</div>
    </Modal>
  );
}
