import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { api, patch, post } from "../api";
import { useAuth } from "../auth";
import { useToast } from "../components/Toasts";
import { ErrorBox, Modal, PageHead, Pill } from "../components/ui";
import { fmtInt } from "../format";
import type { Product } from "../types";

export function ProductsPage() {
  const { can } = useAuth();
  const [editing, setEditing] = useState<Product | "new" | null>(null);
  const { data, error } = useQuery({ queryKey: ["products", "all"], queryFn: () => api<Product[]>("/api/products?include_inactive=true") });
  return (
    <>
      <PageHead title="Products" subtitle="The catalog: what you stock, what it costs, and how long suppliers take."
        actions={can("manager") && <button className="btn primary" onClick={() => setEditing("new")}><Plus />Add product</button>} />
      <ErrorBox error={error} />
      <div className="table-wrap"><table>
        <thead><tr><th>SKU</th><th>Name</th><th className="r">Unit cost</th><th className="r">Lead time</th><th className="r">On hand</th><th>Status</th></tr></thead>
        <tbody>{data?.map((p) => (
          <tr key={p.id} className={can("manager") ? "click" : ""} onClick={() => can("manager") && setEditing(p)}>
            <td className="mono">{p.sku}</td><td>{p.name}</td><td className="r">${p.unit_cost.toFixed(2)}</td><td className="r">{p.lead_time_days} d</td>
            <td className="r">{fmtInt(p.on_hand)}</td><td>{p.track_expiry && <Pill level="info">Expiry</Pill>} {p.is_active ? <Pill level="good">Active</Pill> : <Pill level="neutral">Inactive</Pill>}</td></tr>
        ))}</tbody></table></div>
      {editing && <ProductForm product={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </>
  );
}

function ProductForm({ product, onClose }: { product: Product | null; onClose: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [f, setF] = useState({ sku: product?.sku ?? "", name: product?.name ?? "", unit_cost: product?.unit_cost ?? 10,
    lead_time_days: product?.lead_time_days ?? 3, is_active: product?.is_active ?? true, track_expiry: product?.track_expiry ?? false });
  const [err, setErr] = useState("");
  const save = useMutation({
    mutationFn: () => product
      ? patch(`/api/products/${product.id}`, { name: f.name, unit_cost: f.unit_cost, lead_time_days: f.lead_time_days, is_active: f.is_active, track_expiry: f.track_expiry })
      : post("/api/products", { sku: f.sku, name: f.name, unit_cost: f.unit_cost, lead_time_days: f.lead_time_days, track_expiry: f.track_expiry }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["products"] }); qc.invalidateQueries({ queryKey: ["inventory"] }); toast("good", product ? "Product updated" : "Product added"); onClose(); },
    onError: (e: Error) => setErr(e.message),
  });
  return (
    <Modal title={product ? `Edit ${product.sku}` : "Add a product"} onClose={onClose} width={480}
      footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={save.isPending || !f.sku || !f.name} onClick={() => save.mutate()}>Save</button></>}>
      <div className="grid-2">
        <div className="field"><label htmlFor="sku">SKU</label><input id="sku" className="input mono" disabled={!!product} value={f.sku} onChange={(e) => setF({ ...f, sku: e.target.value })} /></div>
        <div className="field"><label htmlFor="nm">Name</label><input id="nm" className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></div>
        <div className="field"><label htmlFor="uc">Unit cost ($)</label><input id="uc" className="input num" type="number" min={0} step="0.01" value={f.unit_cost} onChange={(e) => setF({ ...f, unit_cost: Number(e.target.value) })} /></div>
        <div className="field"><label htmlFor="lt">Supplier lead time (days)</label><input id="lt" className="input num" type="number" min={0} value={f.lead_time_days} onChange={(e) => setF({ ...f, lead_time_days: Number(e.target.value) })} /></div>
      </div>
      <label className="chk"><input type="checkbox" checked={f.track_expiry} onChange={(e) => setF({ ...f, track_expiry: e.target.checked })} /> Track expiry dates
        <span className="muted" style={{ fontSize: 12 }}> · receiving asks for the lot and expiry date; orders take the soonest-expiring stock first</span></label>
      {product && <label className="chk"><input type="checkbox" checked={f.is_active} onChange={(e) => setF({ ...f, is_active: e.target.checked })} /> Active (can be ordered)</label>}
      <div className="form-err">{err}</div>
    </Modal>
  );
}
