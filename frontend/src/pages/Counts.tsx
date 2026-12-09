import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarPlus, Check, ClipboardCheck, Rows3, Target, TrendingDown, X } from "lucide-react";
import { api, post } from "../api";
import { useAuth } from "../auth";
import { useToast } from "../components/Toasts";
import { CountStatusPill, ReasonPicker, invalidateStock, reasonLabel } from "../components/inventory";
import { ErrorBox, Kpi, Modal, PageHead, Segmented, Spinner } from "../components/ui";
import { fmtDateTime, fmtDay, fmtInt, fmtMoney, timeAgo } from "../format";
import type { Accuracy, StockCount, Warehouse } from "../types";

type Tab = "todo" | "approvals" | "history";
interface CountList { items: StockCount[]; summary: { open: number; awaiting_approval: number; done_today: number; overdue: number }; accuracy: Accuracy }

export function CountsPage() {
  const [params, setParams] = useSearchParams();
  const tab = (params.get("tab") as Tab) || "todo";
  const { can } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const status = tab === "todo" ? "open" : tab === "approvals" ? "awaiting_approval" : "done,rejected,skipped";
  const { data, error } = useQuery({ queryKey: ["counts", status], queryFn: () => api<CountList>(`/api/counts?status=${status}`) });
  const schedule = useMutation({
    mutationFn: () => post<{ scheduled: number }>("/api/counts/schedule"),
    onSuccess: (r) => { invalidateStock(qc); toast(r.scheduled ? "good" : "info", r.scheduled ? `${r.scheduled} counts scheduled` : "Today's counts are already scheduled"); },
    onError: (e: Error) => toast("critical", "Couldn't schedule counts", e.message),
  });
  const [aisleOpen, setAisleOpen] = useState(false);
  const s = data?.summary, acc = data?.accuracy;
  return (
    <>
      <PageHead title="Stock counts" subtitle="Count a few bins every day instead of shutting down for a yearly stock-take."
        actions={<div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <Link className="btn" to="/shrink"><TrendingDown />Shrink report</Link>
          {can("manager") && <button className="btn" onClick={() => setAisleOpen(true)}><Rows3 />Count an aisle</button>}
          {can("manager") && <button className="btn" onClick={() => schedule.mutate()} disabled={schedule.isPending}><CalendarPlus />Schedule today's counts</button>}
        </div>} />
      {aisleOpen && <AisleCount onClose={() => setAisleOpen(false)} />}
      <div className="kpis">
        <Kpi icon={<ClipboardCheck />} label="To count" value={fmtInt(s?.open)} sub={s?.overdue ? `${s.overdue} overdue` : "nothing overdue"} />
        <Kpi icon={<Check />} label="Counted today" value={fmtInt(s?.done_today)} />
        <Kpi icon={<Target />} label="Inventory accuracy" value={acc?.pct != null ? `${acc.pct}%` : "—"}
          sub={acc?.counts ? `${acc.exact} of ${acc.counts} counts matched exactly (30 d)` : "no counts in the last 30 days"} />
        <Kpi label="Awaiting approval" value={fmtInt(s?.awaiting_approval)} sub="large differences" href="/counts?tab=approvals" />
      </div>
      <div className="toolbar">
        <Segmented label="View" value={tab} onChange={(v) => setParams(v === "todo" ? {} : { tab: v }, { replace: true })}
          options={[{ value: "todo", label: `To count${s?.open ? ` (${s.open})` : ""}` }, { value: "approvals", label: `Approvals${s?.awaiting_approval ? ` (${s.awaiting_approval})` : ""}` }, { value: "history", label: "History" }]} />
      </div>
      <CameraBanner />
      {error ? <ErrorBox error={error} /> : !data ? <Spinner /> : tab === "todo" ? <ToDo items={data.items} /> : tab === "approvals" ? <Approvals items={data.items} /> : <History items={data.items} />}
    </>
  );
}

function ToDo({ items }: { items: StockCount[] }) {
  const { can } = useAuth();
  const [active, setActive] = useState<StockCount | null>(null);
  const [site, setSite] = useState("");
  const sites = [...new Set(items.map((i) => i.warehouse))];
  const shown = items.filter((i) => !site || i.warehouse === site);
  if (!items.length) return <div className="card empty-state"><ClipboardCheck /><h3>All caught up</h3><p>No bins are waiting to be counted. New cycle counts are scheduled every day.</p></div>;
  const today = new Date().toISOString().slice(0, 10);
  return (
    <>
      {sites.length > 1 && <div className="toolbar"><Segmented label="Site" value={site} onChange={setSite} options={[{ value: "", label: "All sites" }, ...sites.map((x) => ({ value: x, label: x }))]} /></div>}
      <div className="count-list">
        {shown.map((c) => (
          <button key={c.id} className="count-card" onClick={() => can("operator") && setActive(c)} disabled={!can("operator")}>
            <div className="where"><b className="mono">{c.warehouse} · {c.location}</b>{c.due_date && c.due_date < today && <span className="overdue">overdue</span>}</div>
            <div className="what"><b>{c.name}</b> <span className="mono muted">{c.sku}</span></div>
            {c.recount_requested ? <div className="why muted">Count again: the first count didn't match</div> : <ReasonTags text={c.priority_reason} camera={!!c.camera_disagrees} />}
            <span className="go">Count</span>
          </button>
        ))}
      </div>
      <p className="muted" style={{ fontSize: 12 }}>Counts are blind: you won't see the system number, so you count what's really there. If your number differs, you'll be asked to count once more.</p>
      {active && <BlindCount task={active} onClose={() => setActive(null)} />}
    </>
  );
}

function BlindCount({ task, onClose }: { task: StockCount; onClose: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [step, setStep] = useState<"count" | "recount">(task.recount_requested ? "recount" : "count");
  const [counted, setCounted] = useState("");
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const [needReason, setNeedReason] = useState(false);
  const submit = useMutation({
    mutationFn: () => post<{ outcome: "recount" | "applied" | "awaiting_approval" | "match"; count: StockCount }>(`/api/counts/${task.id}/submit`,
      { counted: parseInt(counted, 10), reason: reason || undefined, note: note || undefined }),
    onSuccess: (r) => {
      invalidateStock(qc);
      if (r.outcome === "recount") { setStep("recount"); setCounted(""); return; }
      const v = r.count.variance ?? 0;
      if (r.outcome === "match") toast("good", "Matches the system", `${task.sku} in ${task.location}`);
      else if (r.outcome === "awaiting_approval") toast("info", "Sent for approval", `Difference of ${v > 0 ? "+" : ""}${v}. A manager will review it.`);
      else toast("good", `Stock corrected (${v > 0 ? "+" : ""}${v})`, `${task.sku} in ${task.location}`);
      onClose();
    },
    onError: (e: Error) => { if (/reason/i.test(e.message)) setNeedReason(true); else toast("critical", "Couldn't save the count", e.message); },
  });
  return (
    <Modal title={`${task.warehouse} · ${task.location}`} subtitle={`${task.name} (${task.sku})`} onClose={onClose} width={440}
      footer={<><button className="btn" onClick={onClose}>Later</button>
        <button className="btn primary" disabled={counted === "" || (needReason && !reason) || submit.isPending} onClick={() => submit.mutate()}>Submit count</button></>}>
      {step === "recount" && <div className="reason" style={{ marginBottom: 10 }}><b>Please count once more.</b> Your first count didn't match the system. Check behind and under other items, and for open boxes.</div>}
      <div className="field"><label htmlFor="bc">How many units are in the bin?</label>
        <input id="bc" className="input num big" type="number" inputMode="numeric" min={0} value={counted} autoFocus
          onChange={(e) => setCounted(e.target.value.replace(/[^0-9]/g, ""))} onKeyDown={(e) => e.key === "Enter" && counted !== "" && !needReason && submit.mutate()} /></div>
      {(step === "recount" || needReason) && <ReasonPicker value={reason} onChange={setReason} id="bc-reason" />}
      {(step === "recount" || needReason) && <p className="hint">If this count still differs from the system, pick a reason. It's only used if there is a difference.</p>}
      <div className="field"><label htmlFor="bn">Note (optional)</label><input id="bn" className="input" value={note} onChange={(e) => setNote(e.target.value)} /></div>
    </Modal>
  );
}

function Approvals({ items }: { items: StockCount[] }) {
  const { can, user } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [notes, setNotes] = useState<Record<number, string>>({});
  const decide = useMutation({
    mutationFn: ({ id, ok }: { id: number; ok: boolean }) => post(`/api/counts/${id}/${ok ? "approve" : "reject"}`, { note: notes[id] || undefined }),
    onSuccess: (_, v) => { invalidateStock(qc); toast("good", v.ok ? "Approved: stock updated" : "Rejected: a recount is scheduled for today"); },
    onError: (e: Error) => toast("critical", "Couldn't record the decision", e.message),
  });
  if (!items.length) return <div className="card empty-state"><Check /><h3>Nothing to approve</h3><p>Large count differences show up here before they change stock.</p></div>;
  return (
    <div className="table-wrap"><table>
      <thead><tr><th>Site · bin</th><th>Product</th><th className="r">System</th><th className="r">Counted</th><th className="r">Difference</th><th>Reason</th><th>Counted by</th><th /></tr></thead>
      <tbody>{items.map((c) => (
        <tr key={c.id}>
          <td className="mono nowrap">{c.warehouse} · {c.location}</td>
          <td><Link to={`/inventory/${c.product_id}`}><b>{c.name}</b></Link> <span className="mono muted">{c.sku}</span></td>
          <td className="r">{fmtInt(c.expected)}</td><td className="r">{fmtInt(c.counted)}</td>
          <td className="r nowrap"><b>{(c.variance ?? 0) > 0 ? "+" : ""}{fmtInt(c.variance)}</b><div className="muted sub-num">{fmtMoney(c.value)}</div></td>
          <td>{reasonLabel(c.reason)}{c.note && <div className="muted" style={{ fontSize: 12 }}>{c.note}</div>}</td>
          <td className="nowrap">{c.counted_by ?? (c.note?.startsWith("Counted by") ? "📷 Camera" : "—")}<div className="muted" style={{ fontSize: 12 }}>{timeAgo(c.counted_at)}</div></td>
          <td className="nowrap">{can("manager") ? (c.counted_by === user?.name && user?.role !== "admin" ? <span className="muted">Needs someone else to approve</span> : <div className="decide">
            <input className="input" placeholder="Note" aria-label="Decision note" value={notes[c.id] ?? ""} onChange={(e) => setNotes({ ...notes, [c.id]: e.target.value })} />
            <button className="btn sm primary" disabled={decide.isPending} onClick={() => decide.mutate({ id: c.id, ok: true })}><Check />Approve</button>
            <button className="btn sm" disabled={decide.isPending} onClick={() => decide.mutate({ id: c.id, ok: false })}><X />Reject</button></div>)
            : <span className="muted">Manager approval</span>}</td>
        </tr>))}</tbody></table></div>
  );
}

function History({ items }: { items: StockCount[] }) {
  if (!items.length) return <div className="card empty-state"><h3>No counts yet</h3></div>;
  const SRC: Record<string, string> = { cycle: "Cycle count", manual: "Manual", import: "CSV import", recount: "Recount", aisle: "Aisle count" };
  return (
    <div className="table-wrap"><table>
      <thead><tr><th>When</th><th>Site · bin</th><th>Product</th><th className="r">System</th><th className="r">Counted</th><th>Result</th><th>Reason</th><th>Type</th><th>By</th></tr></thead>
      <tbody>{items.map((c) => (
        <tr key={c.id}>
          <td className="nowrap" title={fmtDateTime(c.counted_at ?? c.decided_at)}>{timeAgo(c.counted_at ?? c.decided_at ?? c.created_at)}</td>
          <td className="mono nowrap">{c.warehouse} · {c.location}</td>
          <td><Link to={`/inventory/${c.product_id}`} className="mono">{c.sku}</Link></td>
          <td className="r">{fmtInt(c.expected)}</td><td className="r">{fmtInt(c.counted)}</td>
          <td><CountStatusPill c={c} /></td><td>{reasonLabel(c.reason)}{c.decision_note && <div className="muted" style={{ fontSize: 12 }}>{c.decided_by}: {c.decision_note}</div>}</td>
          <td>{SRC[c.source] ?? c.source}{c.due_date && c.source === "cycle" && <div className="muted" style={{ fontSize: 12 }}>for {fmtDay(c.due_date)}</div>}</td>
          <td>{c.note?.startsWith("Counted by") && !c.counted_by ? "📷 Camera" : c.counted_by ?? c.decided_by ?? (c.status === "done" ? "Autopilot" : "—")}</td>
        </tr>))}</tbody></table></div>
  );
}

/** "Never counted; fast mover" → small tags, so a list of cards isn't a wall of repeated text. */
function ReasonTags({ text, camera }: { text: string | null; camera: boolean }) {
  // "Camera mismatch" is live: shown only while the camera's latest reading still disagrees,
  // not because it disagreed when the bin was scheduled.
  const parts = (text ?? "").split(";").map((t) => t.trim()).filter((t) => t && !/camera saw a different number/i.test(t));
  if (camera) parts.unshift("a camera saw a different number");
  if (!parts.length) return null;
  const cls = (t: string) => (/camera|short pick|correction|reject/i.test(t) ? "tag hot" : /fast mover/i.test(t) ? "tag fast" : "tag");
  const label = (t: string) => t.replace(/^never counted$/i, "New bin").replace(/^last counted (\d+) d ago$/i, "$1 d since count")
    .replace(/^a camera saw a different number$/i, "Camera mismatch").replace(/^recent short pick or correction$/i, "Recent short pick")
    .replace(/^requested by /i, "Asked by ").replace(/^fast mover$/i, "Fast mover");
  return <div className="chip-row">{parts.map((t) => <span key={t} className={cls(t)}>{label(t[0].toUpperCase() + t.slice(1))}</span>)}</div>;
}

/** Tells people the cameras are on, so nobody counts bins twice. */
function CameraBanner() {
  const { can } = useAuth();
  const { data } = useQuery({ queryKey: ["inventory-settings"], queryFn: () => api<{ auto_count: boolean }>("/api/settings/inventory") });
  if (!data?.auto_count) return null;
  return (
    <div className="camera-banner" role="status">
      <span aria-hidden="true">📷</span>
      <div><b>Shelf cameras are counting automatically.</b> Bins are counted the moment they're scheduled, so this list stays empty. You only need to act on <b>Approvals</b> (large differences){can("admin") ? <>. Turn it off in <Link to="/settings">Settings</Link>.</> : "."}</div>
    </div>
  );
}

interface Aisle { aisle: string; bins: number; slots: number; units: number; open: number; oldest_days: number | null; never_counted: number }

/** Put every stocked bin in one or more aisles on today's list, e.g. after a messy week or before an audit. */
function AisleCount({ onClose }: { onClose: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const { data: whs } = useQuery({ queryKey: ["warehouses"], queryFn: () => api<Warehouse[]>("/api/warehouses") });
  const [site, setSite] = useState<number | null>(null);
  const wid = site ?? whs?.[0]?.id ?? null;
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const { data } = useQuery({ queryKey: ["counts", "aisles", wid], enabled: wid != null,
    queryFn: () => api<{ warehouse: string; aisles: Aisle[] }>(`/api/counts/aisles?warehouse_id=${wid}`) });
  const chosen = data?.aisles.filter((a) => picked.has(a.aisle)) ?? [];
  const toAdd = chosen.reduce((n, a) => n + a.slots - a.open, 0);
  const toggle = (a: string) => setPicked((p) => { const n = new Set(p); if (n.has(a)) n.delete(a); else n.add(a); return n; });
  const go = useMutation({
    mutationFn: () => post<{ created: number; already_open: number; aisles: string[]; counted_by_camera: number }>("/api/counts/aisle", { warehouse_id: wid, aisles: [...picked] }),
    onSuccess: (r) => {
      invalidateStock(qc);
      qc.invalidateQueries({ queryKey: ["counts"] });
      const where = `${data?.warehouse} aisle${r.aisles.length > 1 ? "s" : ""} ${r.aisles.join(", ")}`;
      toast("good", r.counted_by_camera ? `Shelf cameras counted ${r.counted_by_camera} bins in ${where}` : `${r.created} bins in ${where} added to today's counts`,
        r.already_open ? `${r.already_open} were already on the list` : undefined);
      onClose();
    },
    onError: (e: Error) => toast("critical", "Couldn't add the aisle", e.message),
  });
  return (
    <Modal title="Count an aisle" subtitle="Every stocked bin in the aisles you pick goes on today's count list." onClose={onClose} width={520}
      footer={<><button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn primary" disabled={!picked.size || go.isPending} onClick={() => go.mutate()}>
          {picked.size ? `Count ${fmtInt(toAdd)} bin${toAdd === 1 ? "" : "s"}` : "Pick an aisle"}</button></>}>
      <div className="field"><label htmlFor="ac-site">Warehouse</label>
        <select id="ac-site" className="input" value={wid ?? ""} onChange={(e) => { setSite(Number(e.target.value)); setPicked(new Set()); }}>
          {whs?.map((w) => <option key={w.id} value={w.id}>{w.code} · {w.name}</option>)}
        </select></div>
      {!data ? <Spinner /> : <div className="pick-list" role="group" aria-label="Aisles">
        {data.aisles.map((a) => (
          <label key={a.aisle} className="pick-row" style={{ cursor: "pointer", borderColor: picked.has(a.aisle) ? "var(--accent)" : undefined }}>
            <input type="checkbox" checked={picked.has(a.aisle)} onChange={() => toggle(a.aisle)} />
            <span><b>Aisle {a.aisle}</b> <span className="muted">· {fmtInt(a.slots)} stocked bins, {fmtInt(a.units)} units</span>
              {a.open > 0 && <span className="muted"> · {a.open} already waiting</span>}</span>
            <span className="muted nowrap" style={{ fontSize: 12 }}>{a.never_counted ? `${a.never_counted} of ${a.bins} bins never counted` : a.oldest_days != null ? `oldest count ${a.oldest_days} d` : ""}</span>
          </label>
        ))}
      </div>}
      <p className="hint" style={{ marginBottom: 0 }}>Counts are blind and follow the usual rules: differences need a reason, and large ones wait for a manager. With shelf cameras on, the bins are counted straight away.</p>
    </Modal>
  );
}
