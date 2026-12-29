import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText, Plus, Search, X, Undo2 } from "lucide-react";
import { api, post } from "../api";
import { useAuth } from "../auth";
import { useToast } from "../components/Toasts";
import { Drawer, ErrorBox, Modal, OrderStatusPill, PageHead, Pill, QtyInput, Segmented } from "../components/ui";
import { actorLabel, fmtDateTime, fmtDuration, timeAgo } from "../format";
import type { Customer, OrderDetail, OrderSummary, Product, Warehouse } from "../types";

const PAGE = 50;
const FILTERS = [
  { value: "", label: "All" }, { value: "allocated,picking", label: "In progress" }, { value: "backordered", label: "Backordered" },
  { value: "picked", label: "Ready to ship" }, { value: "shipped", label: "Shipped" }, { value: "cancelled", label: "Cancelled" },
];

export function OrdersPage() {
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const q = params.get("q") ?? "";
  const openId = params.get("id");
  const [page, setPage] = useState(0);
  const [search, setSearch] = useState(q);
  const [creating, setCreating] = useState(() => params.get("new") === "1");  // opened from search: "New order"
  useEffect(() => setPage(0), [status, q]);
  useEffect(() => { const t = setTimeout(() => update({ q: search || null }), 300); return () => clearTimeout(t); }, [search]); // eslint-disable-line

  const update = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    Object.entries(patch).forEach(([k, v]) => (v ? next.set(k, v) : next.delete(k)));
    setParams(next, { replace: true });
  };

  const { data, error, isFetching } = useQuery({
    queryKey: ["orders", status, q, page],
    queryFn: () => api<{ items: OrderSummary[]; total: number; counts: Record<string, number> }>(
      `/api/orders?limit=${PAGE}&offset=${page * PAGE}${status ? `&status=${status}` : ""}${q ? `&q=${encodeURIComponent(q)}` : ""}`),
    placeholderData: keepPreviousData,
  });
  const { data: whs } = useQuery({ queryKey: ["warehouses"], queryFn: () => api<Warehouse[]>("/api/warehouses") });
  const code = (id: number) => whs?.find((w) => w.id === id)?.code ?? `#${id}`;
  const count = (v: string) => v ? v.split(",").reduce((n, s) => n + (data?.counts[s] ?? 0), 0) : Object.values(data?.counts ?? {}).reduce((a, b) => a + b, 0);

  return (
    <>
      <PageHead title="Orders" subtitle="Every customer order: where it ships from, and where it is now."
        actions={can("operator") && <button className="btn primary" onClick={() => setCreating(true)}><Plus />New order</button>} />
      <div className="toolbar">
        <Segmented label="Filter by status" value={status} onChange={(v) => update({ status: v || null })}
          options={FILTERS.map((f) => ({ value: f.value, label: <>{f.label} <span className="n num">{data ? count(f.value) : ""}</span></> }))} />
        <span className="grow" />
        <label className="search"><Search />
          <input className="input" placeholder="Order number, customer or product" value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Search orders" /></label>
      </div>
      <ErrorBox error={error} />
      <div className="table-wrap" style={{ opacity: isFetching && !data ? 0.6 : 1 }}>
        <table>
          <thead><tr><th>Order</th><th>Customer</th><th>Status</th><th>Items</th><th>Ships from</th><th className="r">Placed</th><th className="r">Time to ship</th></tr></thead>
          <tbody>
            {data?.items.length ? data.items.map((o) => (
              <tr key={o.id} className="click" onClick={() => update({ id: String(o.id) })} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && update({ id: String(o.id) })}>
                <td className="mono nowrap">{o.number}{o.reroute_count > 0 && <span title={`Rerouted ${o.reroute_count}×`}> ↻</span>}</td>
                <td>{o.customer}{o.source === "demo" && <span className="muted"> · demo</span>}</td>
                <td><OrderStatusPill status={o.status} /></td>
                <td>{o.items.map((i) => `${i.qty}× ${i.name}`).join(", ")}</td>
                <td>{o.warehouses.map(code).join(" + ") || <span className="muted">—</span>}</td>
                <td className="r" title={fmtDateTime(o.created_at)}>{timeAgo(o.created_at)}</td>
                <td className="r">{o.shipped_at ? fmtDuration((new Date(o.shipped_at).getTime() - new Date(o.created_at).getTime()) / 1000) : <span className="muted">—</span>}</td>
              </tr>
            )) : <tr className="empty-row"><td colSpan={7}>{data ? "No orders match." : "Loading…"}</td></tr>}
          </tbody>
        </table>
      </div>
      {data && data.total > PAGE && (
        <div className="pager">
          <span className="num">{page * PAGE + 1}–{Math.min(data.total, (page + 1) * PAGE)} of {data.total.toLocaleString()}</span>
          <button className="btn sm" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
          <button className="btn sm" disabled={(page + 1) * PAGE >= data.total} onClick={() => setPage(page + 1)}>Next</button>
        </div>
      )}
      {openId && <OrderDrawer id={Number(openId)} onClose={() => update({ id: null })} />}
      {creating && <NewOrderModal customerId={Number(params.get("customer")) || undefined} onClose={() => setCreating(false)} onCreated={(id) => { setCreating(false); update({ id: String(id) }); }} />}
    </>
  );
}

function OrderDrawer({ id, onClose }: { id: number; onClose: () => void }) {
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const { data: o, error } = useQuery({ queryKey: ["order", id], queryFn: () => api<OrderDetail>(`/api/orders/${id}`) });
  const act = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) => post(path, body),
    onSuccess: (_, v) => {
      qc.invalidateQueries({ queryKey: ["order", id] }); qc.invalidateQueries({ queryKey: ["orders"] });
      toast("good", v.path.endsWith("cancel") ? "Order cancelled" : v.path.endsWith("ship") ? "Order shipped" : "Pick confirmed");
    },
    onError: (e: Error) => toast("critical", "Couldn't do that", e.message),
  });

  if (error) return <Drawer title="Order" onClose={onClose}><ErrorBox error={error} /></Drawer>;
  if (!o) return <Drawer title="Order" onClose={onClose}><div className="spinner" /></Drawer>;
  const stage = { allocated: 1, picking: 2, backordered: 1, picked: 3, shipped: 4, cancelled: 0 }[o.status];
  const cancellable = ["allocated", "backordered"].includes(o.status) && !o.allocations.some((a) => a.status === "picked" || a.status === "short");

  return (
    <Drawer title={o.number} badge={<OrderStatusPill status={o.status} />} onClose={onClose}
      footer={<>
        <Link className="btn" to={`/orders/${id}/slip`}><FileText />Packing slip</Link>
        {can("operator") && o.status === "shipped" && <Link className="btn" to={`/returns?order=${id}`}><Undo2 />Start a return</Link>}
        {can("operator") && o.status === "picked" && <button className="btn primary" disabled={act.isPending} onClick={() => act.mutate({ path: `/api/orders/${id}/ship` })}>Mark as shipped</button>}
        {can("operator") && cancellable && <button className="btn danger" disabled={act.isPending} onClick={() => confirm(`Cancel ${o.number}? Reserved stock will be released.`) && act.mutate({ path: `/api/orders/${id}/cancel` })}><X />Cancel order</button>}
      </>}>
      {o.status !== "cancelled" && (
        <div className="steps">{["Received", "Allocated", "Picking", "Picked", "Shipped"].map((s, i) => (
          <div key={s} className={i <= stage ? "done" : o.status === "backordered" && i === 1 ? "bad" : ""}>{s}</div>))}</div>
      )}
      <h4>Details</h4>
      <dl className="kv">
        <dt>Customer</dt><dd>{o.customer_id ? <Link to={`/customers?id=${o.customer_id}`}>{o.customer}</Link> : o.customer}</dd>
        <dt>Placed</dt><dd>{fmtDateTime(o.created_at)}</dd>
        <dt>Shipped</dt><dd>{o.shipped_at ? `${fmtDateTime(o.shipped_at)} (${fmtDuration((new Date(o.shipped_at).getTime() - new Date(o.created_at).getTime()) / 1000)})` : "Not yet"}</dd>
        {o.destination && <><dt>Destination</dt><dd>({o.destination.x.toFixed(0)}, {o.destination.y.toFixed(0)}) on the delivery map</dd></>}
        <dt>Rerouted</dt><dd>{o.reroute_count ? `${o.reroute_count} time${o.reroute_count > 1 ? "s" : ""}` : "No"}</dd>
      </dl>
      <h4>Items</h4>
      <table><thead><tr><th>Product</th><th className="r">Qty</th><th className="r">Waiting for stock</th></tr></thead>
        <tbody>{o.lines.map((l) => <tr key={l.product_id}><td>{l.name} <span className="mono muted">{l.sku}</span></td><td className="r">{l.qty}</td>
          <td className="r">{l.unallocated ? <Pill level="warning">{l.unallocated}</Pill> : <span className="muted">0</span>}</td></tr>)}</tbody></table>
      <h4>Picks</h4>
      {o.allocations.length ? (
        <table><thead><tr><th>Product</th><th>Site · bin</th><th className="r">Picked</th><th>State</th></tr></thead>
          <tbody>{o.allocations.map((a) => (
            <tr key={a.id}><td>{a.name}</td><td className="nowrap">{a.warehouse} · {a.location}</td>
              <td className="r">{a.status === "cancelled" ? <span className="muted">moved</span> : `${a.picked_qty}/${a.qty}`}</td>
              <td>{{ reserved: <Pill level="info">Reserved</Pill>, picked: <Pill level="good">Picked</Pill>, short: <Pill level="serious">Short</Pill>, cancelled: <Pill level="neutral">Released</Pill> }[a.status]}
                {a.status === "reserved" && can("operator") && o.jobs.find((j) => j.id === a.job_id)?.status === "queued" && (
                  <button className="btn sm" style={{ marginLeft: 6 }} disabled={act.isPending} title="Confirm a hand pick"
                    onClick={() => act.mutate({ path: `/api/allocations/${a.id}/pick`, body: { picked: a.qty } })}>Picked by hand</button>)}</td></tr>
          ))}</tbody></table>
      ) : <p className="muted">Nothing reserved yet. Waiting for stock.</p>}
      <h4>History</h4>
      <ul className="feed">{o.history.map((h) => (
        <li key={h.id}><span className="t">{timeAgo(h.created_at)}</span><div>{h.summary}
          <div className="why">{actorLabel(h.actor)}{typeof h.detail?.reason === "string" && h.detail.reason !== "new order" ? ` · ${h.detail.reason}` : ""}</div></div></li>
      ))}</ul>
    </Drawer>
  );
}

const PRESETS = [{ label: "North", x: 15, y: 85 }, { label: "Central", x: 50, y: 50 }, { label: "South", x: 85, y: 10 }];

function NewOrderModal({ onClose, onCreated, customerId }: { onClose: () => void; onCreated: (id: number) => void; customerId?: number }) {
  const toast = useToast();
  const { data: products } = useQuery({ queryKey: ["products"], queryFn: () => api<Product[]>("/api/products") });
  const { data: customers } = useQuery({ queryKey: ["customers", ""], queryFn: () => api<Customer[]>("/api/customers") });
  const [customer, setCustomer] = useState("");
  useEffect(() => { const c = customers?.find((x) => x.id === customerId); if (c && !customer) setCustomer(c.name); }, [customers, customerId]); // eslint-disable-line
  const known = customers?.find((c) => c.name.toLowerCase() === customer.trim().toLowerCase());
  const [lines, setLines] = useState<{ product_id: number; qty: number }[]>([]);
  const [dest, setDest] = useState(PRESETS[0]);
  const [err, setErr] = useState("");
  useEffect(() => { if (products?.length && !lines.length) setLines([{ product_id: products[0].id, qty: 1 }]); }, [products]); // eslint-disable-line

  const create = useMutation({
    mutationFn: () => post<OrderSummary>("/api/orders", known ? { customer_id: known.id, lines } : { customer, destination: { x: dest.x, y: dest.y }, lines }),
    onSuccess: (o) => {
      toast(o.status === "backordered" ? "warning" : "good", `${o.number} placed`,
        o.status === "backordered" ? "Not all of it is in stock. It ships automatically when stock arrives." : "Stock is reserved and a robot will pick it shortly.");
      onCreated(o.id);
    },
    onError: (e: Error) => setErr(e.message),
  });

  return (
    <Modal title="New order" subtitle="The fulfillment agent picks the cheapest site that can ship it, or splits it across sites." onClose={onClose}
      footer={<><button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn primary" disabled={create.isPending || !customer.trim() || !lines.length} onClick={() => create.mutate()}>Place order</button></>}>
      <div className="field"><label htmlFor="cust">Customer</label>
        <input id="cust" className="input" list="customer-list" value={customer} onChange={(e) => setCustomer(e.target.value)} placeholder="Start typing a customer name" autoComplete="off" />
        <datalist id="customer-list">{customers?.map((c) => <option key={c.id} value={c.name}>{[c.city, c.postcode].filter(Boolean).join(" ")}</option>)}</datalist>
        <span className="hint">{known ? `Existing customer${known.address ? ` · ships to ${[known.address, known.city].filter(Boolean).join(", ")}` : ""}` : customer.trim() ? "New customer: they'll be added to Customers." : "Pick an existing customer or type a new name."}</span></div>
      <div className="field"><span className="label">Items</span>
        <div className="lines">{lines.map((l, i) => (
          <div className="line" key={i}>
            <select className="input" value={l.product_id} aria-label="Product" onChange={(e) => setLines(lines.map((x, j) => j === i ? { ...x, product_id: Number(e.target.value) } : x))}>
              {products?.map((p) => <option key={p.id} value={p.id}>{p.name} ({p.sku}) · {p.on_hand?.toLocaleString()} in stock</option>)}
            </select>
            <QtyInput value={l.qty} onChange={(n) => setLines(lines.map((x, j) => j === i ? { ...x, qty: n } : x))} />
            <button className="btn ghost icon" aria-label="Remove item" disabled={lines.length === 1} onClick={() => setLines(lines.filter((_, j) => j !== i))}><X /></button>
          </div>))}</div>
        <button className="btn sm" style={{ justifySelf: "start" }} onClick={() => products && setLines([...lines, { product_id: products[0].id, qty: 1 }])}><Plus />Add item</button></div>
      {!known && <div className="field"><span className="label">Ship to</span>
        <Segmented label="Destination" value={dest.label} onChange={(v) => setDest(PRESETS.find((p) => p.label === v)!)}
          options={PRESETS.map((p) => ({ value: p.label, label: `Near ${p.label}` }))} /></div>}
      <div className="form-err" role="alert">{err}</div>
    </Modal>
  );
}
