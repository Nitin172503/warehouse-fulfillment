import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Expand, Plus, Power, PowerOff } from "lucide-react";
import { api, post } from "../api";
import { useAuth } from "../auth";
import { FloorLegend, FloorMap } from "../components/FloorMap";
import { useToast } from "../components/Toasts";
import { ErrorBox, Modal, PageHead, Pill, Spinner } from "../components/ui";
import { fmtInt } from "../format";
import type { Floor, Warehouse } from "../types";

export function WarehousesPage() {
  const { can } = useAuth();
  const [adding, setAdding] = useState(false);
  const { data: whs, error } = useQuery({ queryKey: ["warehouses"], queryFn: () => api<Warehouse[]>("/api/warehouses") });
  if (error) return <ErrorBox error={error} />;
  if (!whs) return <Spinner />;
  return (
    <>
      <PageHead title="Warehouses & robots" subtitle="Live floor plans. Robots drive their planned routes, and bins shade by stock level."
        actions={can("admin") && <button className="btn" onClick={() => setAdding(true)}><Plus />Add warehouse</button>} />
      <div className="floors">{whs.map((w) => <SiteCard key={w.id} w={w} />)}</div>
      <FloorLegend />
      {adding && <AddWarehouse onClose={() => setAdding(false)} />}
    </>
  );
}

function SiteCard({ w }: { w: Warehouse }) {
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const { data: floor } = useQuery({ queryKey: ["floor", w.id], queryFn: () => api<Floor>(`/api/warehouses/${w.id}/floor`), refetchInterval: 5_000 });
  const toggle = useMutation({
    mutationFn: () => post<{ moved_jobs?: number }>(`/api/warehouses/${w.id}/${w.online ? "offline" : "online"}`),
    onSuccess: (r) => { qc.invalidateQueries(); toast(w.online ? "warning" : "good", w.online ? `${w.code} is offline` : `${w.code} is back online`,
      w.online ? `${r.moved_jobs ?? 0} queued pick jobs were moved to other sites.` : "It takes new orders again."); },
    onError: (e: Error) => toast("critical", "Couldn't change the site", e.message),
  });
  const nav = useNavigate();
  const maxStock = floor ? Math.max(1, ...floor.bins.map((b) => b.on_hand)) : 1;
  const busy = w.robots.filter((r) => r.status === "picking").length;
  return (
    <div className={`card floor${w.online ? "" : " offline"}`}>
      <div className="card-head"><h2>{w.code}</h2><span className="hint">{w.name}</span>
        {w.online ? <Pill level="good">Online</Pill> : <Pill level="critical">Offline</Pill>}
        <div className="right"><Link className="btn sm" to={`/warehouses/${w.id}`} aria-label={`Open the ${w.code} map`} title="Open the big map"><Expand /></Link>
        {can("manager") && <button className={`btn sm${w.online ? " danger" : ""}`} disabled={toggle.isPending}
          onClick={() => (!w.online || confirm(`Take ${w.code} offline? Queued work moves to the other sites.`)) && toggle.mutate()}>
          {w.online ? <><PowerOff />Take offline</> : <><Power />Bring online</>}</button>}</div>
      </div>
      {floor ? <FloorMap floor={floor} maxStock={maxStock} onBin={(b) => nav(`/warehouses/${w.id}?bin=${b.id}`)} /> : <div className="spinner" />}
      <div className="mini-stats">
        <div><b className="num">{busy}/{w.robots.length}</b><span>robots picking</span></div>
        <div><b className="num">{w.queued_jobs}</b><span>jobs queued</span></div>
        <div><b className="num">{fmtInt(w.units_on_hand)}</b><span>units on hand</span></div>
      </div>
      <table style={{ marginTop: 12 }}>
        <thead><tr><th>Robot</th><th>Status</th><th className="r">Battery</th><th className="r">Jobs done</th></tr></thead>
        <tbody>{w.robots.map((r) => (
          <tr key={r.id}><td className="mono">{r.code}</td>
            <td>{{ picking: <Pill level="info">Picking</Pill>, idle: <Pill level="neutral">Idle</Pill>, charging: <Pill level="warning">Charging</Pill> }[r.status] ?? r.status}</td>
            <td className="r">{r.battery}%</td><td className="r">{fmtInt(r.jobs_completed)}</td></tr>
        ))}</tbody>
      </table>
    </div>
  );
}

function AddWarehouse({ onClose }: { onClose: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [f, setF] = useState({ code: "", name: "", x: 50, y: 50, aisles: 4, aisle_length: 8, robots: 3 });
  const [err, setErr] = useState("");
  const save = useMutation({
    mutationFn: () => post("/api/warehouses", f),
    onSuccess: () => { qc.invalidateQueries(); toast("good", `${f.code.toUpperCase()} added`); onClose(); },
    onError: (e: Error) => setErr(e.message),
  });
  const num = (k: keyof typeof f, label: string, min: number, max: number) => (
    <div className="field"><label htmlFor={k}>{label}</label><input id={k} className="input num" type="number" min={min} max={max} value={f[k]}
      onChange={(e) => setF({ ...f, [k]: Number(e.target.value) })} /></div>);
  return (
    <Modal title="Add a warehouse" subtitle="Bins and robots are created from the aisle layout. Stock arrives through purchase orders." onClose={onClose}
      footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={save.isPending || !f.code || !f.name} onClick={() => save.mutate()}>Add warehouse</button></>}>
      <div className="grid-2">
        <div className="field"><label htmlFor="code">Code</label><input id="code" className="input" value={f.code} onChange={(e) => setF({ ...f, code: e.target.value.toUpperCase() })} placeholder="EAST" /></div>
        <div className="field"><label htmlFor="name">Name</label><input id="name" className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="East DC" /></div>
        {num("x", "Map position X (0–100)", 0, 100)}{num("y", "Map position Y (0–100)", 0, 100)}
        {num("aisles", "Aisles", 1, 12)}{num("aisle_length", "Bins per aisle side", 2, 30)}{num("robots", "Robots", 0, 20)}
      </div>
      <div className="form-err">{err}</div>
    </Modal>
  );
}
