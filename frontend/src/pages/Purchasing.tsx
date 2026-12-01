import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, Check, PackageOpen, Plus, X } from "lucide-react";
import { api, post } from "../api";
import { useAuth } from "../auth";
import { useToast } from "../components/Toasts";
import { Drawer, ErrorBox, Modal, PageHead, Pill, QtyInput, Segmented, type Level } from "../components/ui";
import { fmtDateTime, fmtInt, fmtMoney, timeAgo } from "../format";
import type { Product, PurchaseOrder, Warehouse } from "../types";

const STATUS: Record<PurchaseOrder["status"], [Level, string]> = {
  draft: ["warning", "Awaiting approval"], ordered: ["info", "Ordered"], received: ["good", "Received"], cancelled: ["neutral", "Cancelled"],
};

export function PurchasingPage() {
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const [openId, setOpenId] = useState<number | null>(null);
  const prefill = Number(params.get("new")) || undefined;  // ?new=<product id> from the inventory pages
  const [creating, setCreating] = useState(params.has("new"));
  const { data, error } = useQuery({ queryKey: ["purchase-orders", status], queryFn: () => api<PurchaseOrder[]>(`/api/purchase-orders${status ? `?status=${status}` : ""}`) });
  const open = data?.find((p) => p.id === openId);

  return (
    <>
      <PageHead title="Purchase orders" subtitle="Restocking from suppliers. The replenishment agent drafts orders from the forecast; a manager approves them."
        actions={can("operator") && <button className="btn primary" onClick={() => setCreating(true)}><Plus />New purchase order</button>} />
      <div className="toolbar">
        <Segmented label="Status" value={status} onChange={(v) => setParams(v ? { status: v } : {}, { replace: true })}
          options={[{ value: "", label: "All" }, { value: "draft", label: "Awaiting approval" }, { value: "ordered", label: "On the way" }, { value: "received", label: "Received" }]} />
      </div>
      <ErrorBox error={error} />
      <div className="table-wrap"><table>
        <thead><tr><th>PO</th><th>Status</th><th>Site</th><th>Items</th><th className="r">Units</th><th className="r">Value</th><th>Drafted by</th><th className="r">Expected</th><th className="r">Created</th></tr></thead>
        <tbody>{data?.length ? data.map((po) => (
          <tr key={po.id} className="click" onClick={() => setOpenId(po.id)} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && setOpenId(po.id)}>
            <td className="mono nowrap">{po.number}</td><td><Pill level={STATUS[po.status][0]}>{STATUS[po.status][1]}</Pill></td>
            <td>{po.warehouse}</td><td>{po.lines.slice(0, 3).map((l) => l.sku).join(", ")}{po.lines.length > 3 && ` +${po.lines.length - 3}`}</td>
            <td className="r">{fmtInt(po.units)}</td><td className="r">{fmtMoney(po.value)}</td>
            <td>{po.source === "agent" ? <span className="nowrap"><Bot size={14} style={{ verticalAlign: -2 }} /> Agent</span> : "Team"}</td>
            <td className="r">{po.expected_date ?? "—"}</td><td className="r">{timeAgo(po.created_at)}</td></tr>
        )) : <tr className="empty-row"><td colSpan={9}>{data ? "No purchase orders here." : "Loading…"}</td></tr>}</tbody>
      </table></div>
      {open && <PODrawer po={open} onClose={() => setOpenId(null)} />}
      {creating && <NewPO productId={prefill} onClose={() => { setCreating(false); if (prefill) { const n = new URLSearchParams(params); n.delete("new"); setParams(n, { replace: true }); } }} />}
    </>
  );
}

function PODrawer({ po, onClose }: { po: PurchaseOrder; onClose: () => void }) {
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [qty, setQty] = useState<Record<number, number>>(() => Object.fromEntries(po.lines.map((l) => [l.id, l.qty - l.received_qty])));
  const act = useMutation({
    mutationFn: ({ action, body }: { action: string; body?: unknown }) => post(`/api/purchase-orders/${po.id}/${action}`, body),
    onSuccess: (_, v) => { qc.invalidateQueries({ queryKey: ["purchase-orders"] });
      toast("good", { approve: `${po.number} approved and sent`, cancel: `${po.number} cancelled`, receive: `Delivery received for ${po.number}` }[v.action]!,
        v.action === "receive" ? "Stock is on the shelves; backorders are being filled." : undefined); },
    onError: (e: Error) => toast("critical", "Couldn't do that", e.message),
  });
  return (
    <Drawer title={po.number} badge={<Pill level={STATUS[po.status][0]}>{STATUS[po.status][1]}</Pill>} onClose={onClose}
      footer={<>
        {po.status === "draft" && can("manager") && <button className="btn primary" disabled={act.isPending} onClick={() => act.mutate({ action: "approve" })}><Check />Approve & send</button>}
        {po.status === "ordered" && can("operator") && <button className="btn primary" disabled={act.isPending} onClick={() => act.mutate({ action: "receive", body: { lines: qty } })}><PackageOpen />Receive delivery</button>}
        {["draft", "ordered"].includes(po.status) && can("manager") && <button className="btn danger" disabled={act.isPending} onClick={() => confirm(`Cancel ${po.number}?`) && act.mutate({ action: "cancel" })}><X />Cancel</button>}
      </>}>
      <dl className="kv">
        <dt>Site</dt><dd>{po.warehouse}</dd><dt>Supplier</dt><dd>{po.supplier}</dd>
        <dt>Drafted</dt><dd>{fmtDateTime(po.created_at)} by {po.source === "agent" ? "the replenishment agent" : "your team"}</dd>
        {po.ordered_at && <><dt>Ordered</dt><dd>{fmtDateTime(po.ordered_at)}; expected {po.expected_date}</dd></>}
        {po.received_at && <><dt>Received</dt><dd>{fmtDateTime(po.received_at)}</dd></>}
        <dt>Value</dt><dd>{fmtMoney(po.value)}</dd>
      </dl>
      {po.reason && <><h4>Why</h4><div className="reason">{po.reason}</div></>}
      <h4>Lines</h4>
      <table><thead><tr><th>Product</th><th className="r">Ordered</th><th className="r">Received</th>{po.status === "ordered" && <th className="r">Arriving now</th>}</tr></thead>
        <tbody>{po.lines.map((l) => (
          <tr key={l.id}><td>{l.name} <span className="mono muted">{l.sku}</span></td><td className="r">{fmtInt(l.qty)}</td><td className="r">{fmtInt(l.received_qty)}</td>
            {po.status === "ordered" && <td className="r" style={{ width: 130 }}><QtyInput min={0} max={l.qty - l.received_qty} value={qty[l.id] ?? 0} onChange={(n) => setQty({ ...qty, [l.id]: n })} /></td>}</tr>
        ))}</tbody></table>
    </Drawer>
  );
}

function NewPO({ onClose, productId }: { onClose: () => void; productId?: number }) {
  const toast = useToast();
  const qc = useQueryClient();
  const { data: whs } = useQuery({ queryKey: ["warehouses"], queryFn: () => api<Warehouse[]>("/api/warehouses") });
  const { data: products } = useQuery({ queryKey: ["products"], queryFn: () => api<Product[]>("/api/products") });
  const [wh, setWh] = useState<number | null>(null);
  const [supplier, setSupplier] = useState("Default supplier");
  const [lines, setLines] = useState<{ product_id: number; qty: number }[]>([]);
  const [err, setErr] = useState("");
  const warehouseId = wh ?? whs?.[0]?.id;
  const list = lines.length ? lines : products ? [{ product_id: productId ?? products[0].id, qty: 50 }] : [];
  const save = useMutation({
    mutationFn: () => post<PurchaseOrder>("/api/purchase-orders", { warehouse_id: warehouseId, supplier, lines: list }),
    onSuccess: (po) => { qc.invalidateQueries({ queryKey: ["purchase-orders"] }); toast("good", `${po.number} drafted`, "A manager needs to approve it before it's sent."); onClose(); },
    onError: (e: Error) => setErr(e.message),
  });
  return (
    <Modal title="New purchase order" subtitle="Drafts need a manager's approval before they're sent to the supplier." onClose={onClose}
      footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={save.isPending || !warehouseId} onClick={() => save.mutate()}>Create draft</button></>}>
      <div className="grid-2">
        <div className="field"><label htmlFor="wh">Deliver to</label><select id="wh" className="input" value={warehouseId} onChange={(e) => setWh(Number(e.target.value))}>
          {whs?.map((w) => <option key={w.id} value={w.id}>{w.code} · {w.name}</option>)}</select></div>
        <div className="field"><label htmlFor="sup">Supplier</label><input id="sup" className="input" value={supplier} onChange={(e) => setSupplier(e.target.value)} /></div>
      </div>
      <div className="field"><span className="label">Items</span>
        <div className="lines">{list.map((l, i) => (
          <div className="line" key={i}>
            <select className="input" aria-label="Product" value={l.product_id} onChange={(e) => setLines(list.map((x, j) => j === i ? { ...x, product_id: Number(e.target.value) } : x))}>
              {products?.map((p) => <option key={p.id} value={p.id}>{p.name} ({p.sku})</option>)}</select>
            <QtyInput value={l.qty} onChange={(n) => setLines(list.map((x, j) => j === i ? { ...x, qty: n } : x))} />
            <button className="btn ghost icon" aria-label="Remove" disabled={list.length === 1} onClick={() => setLines(list.filter((_, j) => j !== i))}><X /></button>
          </div>))}</div>
        <button className="btn sm" style={{ justifySelf: "start" }} onClick={() => products && setLines([...list, { product_id: products[0].id, qty: 50 }])}><Plus />Add item</button></div>
      <div className="form-err">{err}</div>
    </Modal>
  );
}
