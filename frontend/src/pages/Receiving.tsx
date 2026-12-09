import { Fragment, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCheck, PackageCheck, PackageOpen, Truck } from "lucide-react";
import { api, post } from "../api";
import { useAuth } from "../auth";
import { useToast } from "../components/Toasts";
import { Drawer, ErrorBox, PageHead, Pill, QtyInput, Segmented } from "../components/ui";
import { fmtDateTime, fmtDay, fmtInt, timeAgo } from "../format";
import type { LocationRow, PurchaseOrder, PutAway } from "../types";

const today = () => new Date().toLocaleDateString("en-CA");  // YYYY-MM-DD in local time
const left = (l: PurchaseOrder["lines"][number]) => Math.max(0, l.qty - l.received_qty - l.damaged_qty);
const outstanding = (po: PurchaseOrder) => po.lines.reduce((n, l) => n + left(l), 0);

function Due({ date }: { date: string | null }) {
  if (!date) return <span className="muted">—</span>;
  const t = today();
  if (date < t) return <Pill level="critical">Late · {date}</Pill>;
  if (date === t) return <Pill level="warning">Due today</Pill>;
  return <span className="num">{date}</span>;
}

export function ReceivingPage() {
  const [picked, setPicked] = useState<PurchaseOrder | null>(null);  // kept so the put-away list survives the PO leaving this list
  const { data, error } = useQuery({ queryKey: ["purchase-orders", "ordered"], queryFn: () => api<PurchaseOrder[]>("/api/purchase-orders?status=ordered") });
  const { data: recent } = useQuery({ queryKey: ["purchase-orders", "received", "recent"], queryFn: () => api<PurchaseOrder[]>("/api/purchase-orders?status=received&limit=8") });
  const inbound = [...(data ?? [])].sort((a, b) => (a.expected_date ?? "9999").localeCompare(b.expected_date ?? "9999"));
  const late = inbound.filter((p) => p.expected_date && p.expected_date < today()).length;
  const dueToday = inbound.filter((p) => p.expected_date === today()).length;
  const open = picked && (data?.find((p) => p.id === picked.id) ?? picked);

  return (
    <>
      <PageHead title="Receiving" subtitle="Deliveries on the way from suppliers. Count what arrived and set aside anything damaged. Good stock goes straight onto the shelves and fills backorders." />
      <div className="kpi-strip receiving-strip">
        <div><Truck /><b className="num">{fmtInt(inbound.length)}</b><span>on the way</span></div>
        <div><PackageOpen /><b className="num">{fmtInt(inbound.reduce((n, p) => n + outstanding(p), 0))}</b><span>units expected</span></div>
        <div className={dueToday ? "warn" : ""}><PackageCheck /><b className="num">{dueToday}</b><span>due today</span></div>
        <div className={late ? "bad" : ""}><Truck /><b className="num">{late}</b><span>late</span></div>
      </div>
      <ErrorBox error={error} />
      <div className="table-wrap"><table>
        <thead><tr><th>PO</th><th>Site</th><th>Supplier</th><th>Items</th><th className="r">Still expected</th><th className="r">Arrived so far</th><th>Expected</th></tr></thead>
        <tbody>{inbound.length ? inbound.map((po) => {
          const got = po.lines.reduce((n, l) => n + l.received_qty + l.damaged_qty, 0);
          return (
            <tr key={po.id} className="click" onClick={() => setPicked(po)} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && setPicked(po)}>
              <td className="mono nowrap">{po.number}</td><td>{po.warehouse}</td><td>{po.supplier}</td>
              <td>{po.lines.slice(0, 3).map((l) => l.sku).join(", ")}{po.lines.length > 3 && ` +${po.lines.length - 3}`}</td>
              <td className="r">{fmtInt(outstanding(po))}</td>
              <td className="r">{got ? <Pill level="info">{fmtInt(got)} of {fmtInt(po.units)}</Pill> : <span className="muted">—</span>}</td>
              <td><Due date={po.expected_date} /></td></tr>
          );
        }) : <tr className="empty-row"><td colSpan={7}>{data ? <>Nothing on the way. Approved <Link to="/purchasing">purchase orders</Link> show up here until they arrive.</> : "Loading…"}</td></tr>}</tbody>
      </table></div>

      {!!recent?.length && <>
        <h3 className="section-title">Recently received</h3>
        <div className="table-wrap"><table>
          <thead><tr><th>PO</th><th>Site</th><th>Supplier</th><th className="r">Stocked</th><th className="r">Damaged</th><th className="r">Never arrived</th><th className="r">Received</th></tr></thead>
          <tbody>{recent.map((po) => {
            const stocked = po.lines.reduce((n, l) => n + l.received_qty, 0), dmg = po.lines.reduce((n, l) => n + l.damaged_qty, 0);
            const missing = po.lines.reduce((n, l) => n + left(l), 0);
            return (
              <tr key={po.id}><td className="mono nowrap">{po.number}</td><td>{po.warehouse}</td><td>{po.supplier}</td>
                <td className="r">{fmtInt(stocked)}</td><td className="r">{dmg ? <Pill level="warning">{dmg}</Pill> : "0"}</td>
                <td className="r">{missing ? <Pill level="critical">{missing}</Pill> : "0"}</td><td className="r">{timeAgo(po.received_at)}</td></tr>
            );
          })}</tbody></table></div>
      </>}
      {open && <ReceiveDrawer key={open.id} po={open} onClose={() => setPicked(null)} />}
    </>
  );
}

function ReceiveDrawer({ po, onClose }: { po: PurchaseOrder; onClose: () => void }) {
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [good, setGood] = useState<Record<number, number>>(() => Object.fromEntries(po.lines.map((l) => [l.id, left(l)])));
  const [bad, setBad] = useState<Record<number, number>>({});
  const [where, setWhere] = useState<"auto" | "bin">("auto");
  const [bin, setBin] = useState<number | null>(null);
  const [done, setDone] = useState<PutAway[] | null>(null);
  const [lots, setLots] = useState<Record<number, { lot_code: string; expiry_date: string }>>({});
  const setLot = (id: number, k: "lot_code" | "expiry_date", v: string) => setLots({ ...lots, [id]: { ...{ lot_code: "", expiry_date: "" }, ...lots[id], [k]: v } });
  const minDate = new Date().toISOString().slice(0, 10);
  const missingDate = po.lines.some((l) => l.track_expiry && (good[l.id] ?? 0) > 0 && !lots[l.id]?.expiry_date);
  const { data: bins } = useQuery({ enabled: where === "bin", queryKey: ["locations", po.warehouse_id], queryFn: () => api<LocationRow[]>(`/api/locations?warehouse_id=${po.warehouse_id}`) });
  const binId = bin ?? bins?.[0]?.id;
  const goodTotal = po.lines.reduce((n, l) => n + (good[l.id] ?? 0), 0);
  const badTotal = po.lines.reduce((n, l) => n + (bad[l.id] ?? 0), 0);
  const total = goodTotal + badTotal;

  const receive = useMutation({
    mutationFn: () => post<PurchaseOrder & { received_now: number; damaged_now: number; put_away: PutAway[] }>(`/api/purchase-orders/${po.id}/receive`,
      { lines: good, damaged: bad, location_id: where === "bin" ? binId : null,
        lots: Object.fromEntries(Object.entries(lots).filter(([, v]) => v.expiry_date).map(([k, v]) => [k, { lot_code: v.lot_code || null, expiry_date: v.expiry_date }])) }),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ["purchase-orders"] });
      toast("good", `${r.received_now} units received on ${po.number}`,
        (r.damaged_now ? `${r.damaged_now} damaged units set aside. ` : "") + (r.status === "received" ? "This delivery is complete." : "The rest is still expected."));
      setDone(r.put_away);
    },
    onError: (e: Error) => toast("critical", "Couldn't receive that", e.message),
  });
  const closeShort = useMutation({
    mutationFn: () => post<{ written_off: number }>(`/api/purchase-orders/${po.id}/close-short`, {}),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["purchase-orders"] }); toast("warning", `${po.number} closed short`, `${r.written_off} units won't arrive.`); onClose(); },
    onError: (e: Error) => toast("critical", "Couldn't close it", e.message),
  });
  const anyArrived = po.lines.some((l) => l.received_qty || l.damaged_qty);

  if (done) return (
    <Drawer title={po.number} badge={<Pill level="good">Put away</Pill>} onClose={onClose}
      footer={<button className="btn primary" onClick={onClose}><CheckCheck />Done</button>}>
      <p className="secondary">Put the good stock on these shelves:</p>
      <table><thead><tr><th>Product</th><th>Bin</th><th className="r">Units</th></tr></thead>
        <tbody>{done.length ? done.map((p, i) => <tr key={i}><td>{p.name} <span className="mono muted">{p.sku}</span>
          {p.lot && <div className="muted" style={{ fontSize: 12 }}>Lot <span className="mono">{p.lot}</span>{p.expiry && ` · expires ${fmtDay(p.expiry)}`}</div>}</td>
          <td className="mono">{p.location}</td><td className="r">{fmtInt(p.qty)}</td></tr>)
          : <tr className="empty-row"><td colSpan={3}>Nothing to put away: everything was damaged.</td></tr>}</tbody></table>
    </Drawer>
  );

  return (
    <Drawer title={po.number} badge={<Due date={po.expected_date} />} onClose={onClose}
      footer={<>
        {can("operator") && <button className="btn primary" disabled={receive.isPending || total === 0 || (where === "bin" && !binId) || missingDate}
          title={missingDate ? "Enter the expiry date for every product that tracks expiry" : undefined} onClick={() => receive.mutate()}><PackageOpen />{goodTotal ? `Receive ${fmtInt(goodTotal)} units` : "Record damage"}{goodTotal && badTotal ? ` · ${fmtInt(badTotal)} damaged` : ""}</button>}
        {can("manager") && anyArrived && <button className="btn" disabled={closeShort.isPending}
          onClick={() => confirm(`Close ${po.number} short? The ${fmtInt(outstanding(po))} units still expected will be written off as never arriving.`) && closeShort.mutate()}>Close short</button>}
      </>}>
      <dl className="kv">
        <dt>Site</dt><dd>{po.warehouse}</dd><dt>Supplier</dt><dd>{po.supplier}</dd>
        <dt>Ordered</dt><dd>{fmtDateTime(po.ordered_at)}</dd>
      </dl>
      <h4>What arrived</h4>
      <p className="muted" style={{ fontSize: 12, marginTop: 0 }}>Good units go on the shelves. Damaged units are recorded against the supplier and never stocked.</p>
      <table className="receive-table"><thead><tr><th>Product</th><th className="r">Expected</th><th className="r">Good</th><th className="r">Damaged</th></tr></thead>
        <tbody>{po.lines.map((l) => {
          const max = left(l);
          return (<Fragment key={l.id}>
            <tr><td>{l.name} <span className="mono muted">{l.sku}</span>{(l.received_qty > 0 || l.damaged_qty > 0) && <div className="muted" style={{ fontSize: 12 }}>{l.received_qty} stocked{l.damaged_qty ? `, ${l.damaged_qty} damaged` : ""} so far</div>}</td>
              <td className="r">{fmtInt(max)}</td>
              <td className="r" style={{ width: 120 }}>{max ? <QtyInput min={0} max={max - (bad[l.id] ?? 0)} value={good[l.id] ?? 0} onChange={(n) => setGood({ ...good, [l.id]: n })} /> : <span className="muted">Done</span>}</td>
              <td className="r" style={{ width: 120 }}>{max ? <QtyInput min={0} max={max} value={bad[l.id] ?? 0} onChange={(n) => { setBad({ ...bad, [l.id]: n }); setGood({ ...good, [l.id]: Math.min(good[l.id] ?? 0, max - n) }); }} /> : null}</td></tr>
            {l.track_expiry && max > 0 && (good[l.id] ?? 0) > 0 && <tr className="lot-row"><td colSpan={4}>
              <div className="lot-inputs">
                <label><span>Lot / batch</span><input className="input" placeholder={po.number} maxLength={40} value={lots[l.id]?.lot_code ?? ""} onChange={(e) => setLot(l.id, "lot_code", e.target.value)} /></label>
                <label><span>Expiry date <b aria-hidden>*</b></span><input className="input" type="date" min={minDate} required value={lots[l.id]?.expiry_date ?? ""} onChange={(e) => setLot(l.id, "expiry_date", e.target.value)} /></label>
              </div></td></tr>}
          </Fragment>);
        })}</tbody></table>
      <h4>Where it goes</h4>
      <Segmented label="Put-away" value={where} onChange={setWhere} options={[{ value: "auto", label: "Best bins (automatic)" }, { value: "bin", label: "One bin I choose" }]} />
      {where === "auto"
        ? <p className="muted" style={{ fontSize: 12 }}>Fills bins that already hold the product first, then empty ones. You'll see the list of bins after receiving.</p>
        : <div className="field" style={{ marginTop: 10 }}><label htmlFor="bin">Bin at {po.warehouse}</label>
          <select id="bin" className="input" value={binId ?? ""} onChange={(e) => setBin(Number(e.target.value))}>
            {bins?.map((b) => <option key={b.id} value={b.id}>{b.code} · {b.capacity ? `${b.load}/${b.capacity} full` : `${b.load} units`}{b.contents.length ? ` · ${b.contents.slice(0, 2).join(", ")}` : " · empty"}</option>)}
          </select></div>}
    </Drawer>
  );
}
