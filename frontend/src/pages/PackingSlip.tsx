import { useEffect } from "react";
import { Link, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Printer } from "lucide-react";
import { api } from "../api";
import { Barcode } from "../components/Barcode";
import { ErrorBox, Spinner } from "../components/ui";
import { fmtDateTime, fmtInt } from "../format";
import type { Customer, OrderDetail } from "../types";

/** A printable packing slip: ship-to address, items with where they were picked, and an order barcode. */
export function PackingSlipPage() {
  const { id } = useParams();
  const { data: o, error } = useQuery({ queryKey: ["order", Number(id)], queryFn: () => api<OrderDetail>(`/api/orders/${id}`) });
  const { data: c } = useQuery({ enabled: !!o?.customer_id, queryKey: ["customer", o?.customer_id], queryFn: () => api<Customer>(`/api/customers/${o!.customer_id}`) });
  useEffect(() => { if (o) document.title = `Packing slip ${o.number}`; }, [o]);
  if (error) return <ErrorBox error={error} />;
  if (!o) return <Spinner />;
  const picks = (pid: number) => o.allocations.filter((a) => a.product_id === pid && a.status !== "cancelled")
    .map((a) => `${a.warehouse} ${a.location} ×${a.status === "reserved" ? a.qty : a.picked_qty}`).join(", ");
  return (
    <>
      <div className="toolbar no-print">
        <Link to={`/orders?id=${o.id}`} className="back"><ArrowLeft />Back to the order</Link>
        <span className="grow" />
        <button className="btn primary" onClick={() => window.print()}><Printer />Print packing slip</button>
      </div>
      <article className="slip">
        <header>
          <div><div className="slip-brand">Warehouse Control</div><h1>Packing slip</h1></div>
          <div className="slip-code"><Barcode value={o.number} height={46} /></div>
        </header>
        <section className="slip-meta">
          <div><span>Order</span><b>{o.number}</b></div>
          <div><span>Placed</span><b>{fmtDateTime(o.created_at)}</b></div>
          <div><span>Status</span><b style={{ textTransform: "capitalize" }}>{o.status === "picked" ? "Ready to ship" : o.status}</b></div>
          <div><span>Units</span><b>{fmtInt(o.units)}</b></div>
        </section>
        <section className="slip-ship">
          <span>Ship to</span>
          <b>{c?.name ?? o.customer}</b>
          {c && [c.address, [c.city, c.postcode].filter(Boolean).join(" "), c.country].filter(Boolean).map((l) => <div key={l}>{l}</div>)}
          {c?.phone && <div>{c.phone}</div>}
        </section>
        <table className="slip-items">
          <thead><tr><th>SKU</th><th>Item</th><th className="r">Qty</th><th>Picked from</th><th className="r">Packed</th></tr></thead>
          <tbody>{o.lines.map((l) => (
            <tr key={l.product_id}><td className="mono">{l.sku}</td><td>{l.name}</td><td className="r num"><b>{fmtInt(l.qty)}</b></td>
              <td className="muted">{picks(l.product_id) || "—"}</td><td className="r"><span className="tick" /></td></tr>
          ))}</tbody>
        </table>
        <footer className="slip-sign">
          <div><span>Packed by</span><i /></div><div><span>Checked by</span><i /></div><div><span>Date</span><i /></div>
        </footer>
      </article>
    </>
  );
}
