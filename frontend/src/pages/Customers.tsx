import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Search, ShoppingCart } from "lucide-react";
import { api, patch, post } from "../api";
import { useAuth } from "../auth";
import { useToast } from "../components/Toasts";
import { Drawer, ErrorBox, Modal, OrderStatusPill, PageHead, Spinner } from "../components/ui";
import { fmtInt, timeAgo } from "../format";
import type { Customer, OrderStatus } from "../types";

type Detail = Customer & { order_history: { id: number; number: string; status: OrderStatus; created_at: string; shipped_at: string | null; units: number }[] };

/** Customers: who orders ship to, their address, and their order history. */
export function CustomersPage() {
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const [q, setQ] = useState(params.get("q") ?? "");
  const [term, setTerm] = useState(q);
  const [editing, setEditing] = useState<Customer | "new" | null>(() => (params.get("new") === "1" ? "new" : null));
  useEffect(() => { const t = setTimeout(() => setTerm(q), 250); return () => clearTimeout(t); }, [q]);
  const { data, error } = useQuery({ queryKey: ["customers", term], queryFn: () => api<Customer[]>(`/api/customers${term ? `?q=${encodeURIComponent(term)}` : ""}`) });
  const openId = Number(params.get("id")) || null;
  const open = (id: number | null) => { const n = new URLSearchParams(params); id ? n.set("id", String(id)) : n.delete("id"); setParams(n, { replace: true }); };
  if (error) return <ErrorBox error={error} />;
  return (
    <>
      <PageHead title="Customers" subtitle={data ? `${fmtInt(data.length)} customer${data.length === 1 ? "" : "s"}` : undefined}
        actions={can("operator") && <button className="btn primary" onClick={() => setEditing("new")}><Plus />New customer</button>} />
      <div className="toolbar">
        <label className="search" style={{ flex: 1, maxWidth: 420 }}><Search /><input className="input" placeholder="Search name, email, city or postcode" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search customers" /></label>
      </div>
      {!data ? <Spinner /> : (
        <div className="table-wrap"><table>
          <thead><tr><th>Customer</th><th>Contact</th><th>Address</th><th className="r">Orders</th><th className="r">Units</th><th className="r">Last order</th></tr></thead>
          <tbody>{data.length ? data.map((c) => (
            <tr key={c.id} className="click" tabIndex={0} onClick={() => open(c.id)} onKeyDown={(e) => e.key === "Enter" && open(c.id)}>
              <td><b>{c.name}</b></td>
              <td>{c.email ?? <span className="muted">—</span>}{c.phone && <div className="muted sub-num">{c.phone}</div>}</td>
              <td>{[c.address, c.city, c.postcode].filter(Boolean).join(", ") || <span className="muted">—</span>}</td>
              <td className="r num">{fmtInt(c.orders)}</td><td className="r num">{fmtInt(c.units)}</td>
              <td className="r">{c.last_order_at ? timeAgo(c.last_order_at) : <span className="muted">never</span>}</td>
            </tr>
          )) : <tr className="empty-row"><td colSpan={6}>{term ? "No customers match." : "No customers yet. They're added automatically when you place an order for a new name."}</td></tr>}</tbody>
        </table></div>
      )}
      {openId && <CustomerDrawer id={openId} onClose={() => open(null)} onEdit={(c) => setEditing(c)} />}
      {editing && <CustomerForm customer={editing === "new" ? null : editing} onClose={() => setEditing(null)} onSaved={(c) => { setEditing(null); open(c.id); }} />}
    </>
  );
}

function CustomerDrawer({ id, onClose, onEdit }: { id: number; onClose: () => void; onEdit: (c: Customer) => void }) {
  const { can } = useAuth();
  const { data: c, error } = useQuery({ queryKey: ["customer", id], queryFn: () => api<Detail>(`/api/customers/${id}`) });
  if (error) return <Drawer title="Customer" onClose={onClose}><ErrorBox error={error} /></Drawer>;
  if (!c) return <Drawer title="Customer" onClose={onClose}><Spinner /></Drawer>;
  return (
    <Drawer title={c.name} onClose={onClose} footer={can("operator") ? <>
      <Link className="btn primary" to={`/orders?new=1&customer=${c.id}`}><ShoppingCart />New order</Link>
      <button className="btn" onClick={() => onEdit(c)}><Pencil />Edit</button></> : undefined}>
      <div className="mini-stats"><div><b className="num">{fmtInt(c.orders)}</b><span>orders</span></div><div><b className="num">{fmtInt(c.units)}</b><span>units</span></div>
        <div><b>{c.last_order_at ? timeAgo(c.last_order_at) : "—"}</b><span>last order</span></div></div>
      <h4>Contact & address</h4>
      <dl className="kv">
        <dt>Email</dt><dd>{c.email ? <a href={`mailto:${c.email}`}>{c.email}</a> : "—"}</dd>
        <dt>Phone</dt><dd>{c.phone ?? "—"}</dd>
        <dt>Address</dt><dd>{[c.address, c.city, c.postcode, c.country].filter(Boolean).join(", ") || "—"}</dd>
        <dt>Map position</dt><dd>({c.x.toFixed(0)}, {c.y.toFixed(0)}) · used to pick the nearest warehouse</dd>
        {c.notes && <><dt>Notes</dt><dd style={{ whiteSpace: "pre-wrap" }}>{c.notes}</dd></>}
      </dl>
      <h4>Orders</h4>
      {c.order_history.length ? <table className="compact"><tbody>{c.order_history.map((o) => (
        <tr key={o.id}><td><Link to={`/orders?id=${o.id}`}>{o.number}</Link></td><td><OrderStatusPill status={o.status} /></td>
          <td className="r num">{fmtInt(o.units)} units</td><td className="r muted">{timeAgo(o.created_at)}</td></tr>
      ))}</tbody></table> : <p className="muted">No orders yet.</p>}
    </Drawer>
  );
}

function CustomerForm({ customer, onClose, onSaved }: { customer: Customer | null; onClose: () => void; onSaved: (c: Customer) => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const blank = { name: "", email: "", phone: "", address: "", city: "", postcode: "", country: "", notes: "", x: 50, y: 50 };
  const [f, setF] = useState(customer ? { ...blank, ...Object.fromEntries(Object.entries(customer).map(([k, v]) => [k, v ?? ""])) } as typeof blank : blank);
  const [err, setErr] = useState("");
  const body = () => ({ ...Object.fromEntries(Object.entries(f).map(([k, v]) => [k, typeof v === "string" ? (v.trim() || null) : v])), name: f.name.trim() });
  const save = useMutation({
    mutationFn: () => customer ? patch<Customer>(`/api/customers/${customer.id}`, body()) : post<Customer>("/api/customers", body()),
    onSuccess: (c) => { qc.invalidateQueries({ queryKey: ["customers"] }); qc.invalidateQueries({ queryKey: ["customer"] }); toast("good", customer ? "Customer updated" : `${c.name} added`); onSaved(c); },
    onError: (e: Error) => setErr(e.message),
  });
  const field = (k: keyof typeof blank, label: string, type = "text") => (
    <div className="field"><label htmlFor={`c-${k}`}>{label}</label><input id={`c-${k}`} className="input" type={type} value={f[k] as string} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></div>
  );
  return (
    <Modal title={customer ? `Edit ${customer.name}` : "New customer"} onClose={onClose} width={560}
      footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={!f.name.trim() || save.isPending} onClick={() => save.mutate()}>Save</button></>}>
      {field("name", "Name")}
      <div className="grid-2">{field("email", "Email", "email")}{field("phone", "Phone", "tel")}</div>
      {field("address", "Street address")}
      <div className="grid-2">{field("city", "City")}{field("postcode", "Postcode")}</div>
      {field("country", "Country")}
      <div className="grid-2">
        <div className="field"><label htmlFor="c-x">Map position: across (0–100)</label><input id="c-x" className="input num" type="number" min={0} max={100} value={f.x} onChange={(e) => setF({ ...f, x: Number(e.target.value) })} /></div>
        <div className="field"><label htmlFor="c-y">Map position: up (0–100)</label><input id="c-y" className="input num" type="number" min={0} max={100} value={f.y} onChange={(e) => setF({ ...f, y: Number(e.target.value) })} /></div>
      </div>
      <div className="field"><label htmlFor="c-notes">Notes</label><textarea id="c-notes" className="input" rows={3} value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} /></div>
      <div className="form-err" role="alert">{err}</div>
    </Modal>
  );
}
