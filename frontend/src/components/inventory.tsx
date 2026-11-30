import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ScanLine, Upload } from "lucide-react";
import { ApiError, api, post } from "../api";
import { fmtInt } from "../format";
import type { Bin, InventoryAlerts, LocationRow, StockCount } from "../types";
import { useToast } from "./Toasts";
import { Modal, Pill } from "./ui";

export const REASONS_FALLBACK = [
  { value: "miscount", label: "Miscounted before" }, { value: "damaged", label: "Damaged" }, { value: "lost", label: "Lost or missing" },
  { value: "found", label: "Found extra" }, { value: "expired", label: "Expired" }, { value: "other", label: "Other" },
];
const SYSTEM_REASONS: Record<string, string> = { camera: "Camera", short_pick: "Short pick", import: "CSV import", approved: "Approved" };

export function useInventoryMeta() {
  return useQuery({ queryKey: ["inventory-alerts"], queryFn: () => api<InventoryAlerts>("/api/inventory/alerts"), staleTime: 15_000 });
}

export function reasonLabel(value: string | null | undefined, reasons = REASONS_FALLBACK) {
  if (!value) return "";
  return reasons.find((r) => r.value === value)?.label ?? SYSTEM_REASONS[value] ?? value;
}

export function invalidateStock(qc: ReturnType<typeof useQueryClient>) {
  for (const k of ["bins", "inventory", "product-detail", "movements", "counts", "inventory-alerts", "locations", "dashboard"])
    qc.invalidateQueries({ queryKey: [k] });
}

export function ReasonPicker({ value, onChange, id = "reason" }: { value: string; onChange: (v: string) => void; id?: string }) {
  const { data } = useInventoryMeta();
  const reasons = data?.reasons ?? REASONS_FALLBACK;
  return (
    <div className="field">
      <label htmlFor={id}>Reason for the difference</label>
      <div className="chips" role="radiogroup" aria-label="Reason" id={id}>
        {reasons.map((r) => (
          <button key={r.value} type="button" role="radio" aria-checked={value === r.value} className={`chip${value === r.value ? " on" : ""}`}
            onClick={() => onChange(r.value)}>{r.label}</button>
        ))}
      </div>
    </div>
  );
}

const signed = (n: number) => `${n > 0 ? "+" : ""}${fmtInt(n)}`;

/** Count one bin where the system number is visible. Handles "the bin changed while you were
 * counting", requires a reason for any difference, and explains when a manager must approve. */
export function CountModal({ bin, onClose }: { bin: Bin; onClose: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const { data: meta } = useInventoryMeta();
  const [expected, setExpected] = useState(bin.on_hand);
  const [counted, setCounted] = useState<string>(String(bin.on_hand));
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const [conflict, setConflict] = useState<{ current: number } | null>(null);
  const n = Math.max(0, parseInt(counted, 10) || 0);
  const diff = n - expected;
  const rules = meta?.settings;
  const bigDiff = !!rules && diff !== 0 && (Math.abs(diff) > rules.approval_units);
  const save = useMutation({
    mutationFn: () => post<{ outcome: "applied" | "awaiting_approval"; delta: number }>("/api/inventory/adjust", {
      location_id: bin.location_id, product_id: bin.product_id, counted: n, expected, reason: diff ? reason : undefined, note: note || undefined }),
    onSuccess: (r) => {
      invalidateStock(qc);
      if (r.outcome === "awaiting_approval") toast("info", "Sent for approval", `A ${signed(diff)} difference needs a manager before stock changes.`);
      else toast("good", r.delta ? `Count saved (${signed(r.delta)})` : "Count matches the system");
      onClose();
    },
    onError: (e: Error) => {
      if (e instanceof ApiError && e.data?.code === "count_conflict") { setConflict({ current: Number(e.data.current) }); return; }
      toast("critical", "Couldn't save the count", e.message);
    },
  });
  const ready = counted !== "" && (diff === 0 || !!reason);
  return (
    <Modal title={`Count ${bin.sku} · ${bin.warehouse} ${bin.location}`} subtitle={bin.name} onClose={onClose} width={480}
      footer={<><button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn primary" disabled={!ready || save.isPending || !!conflict} onClick={() => save.mutate()}>
          {bigDiff ? "Send for approval" : "Save count"}</button></>}>
      <div className="mini-stats" style={{ marginBottom: 12 }}>
        <div><span>System</span><b className="num">{fmtInt(expected)}</b></div>
        <div><span>Promised to orders</span><b className="num">{fmtInt(bin.reserved)}</b></div>
        <div><span>Difference</span><b className="num" style={{ color: diff ? "var(--warning-text)" : undefined }}>{counted === "" ? "–" : signed(diff)}</b></div>
      </div>
      {conflict && (
        <div className="error-box" role="alert">
          <b>This bin changed while you were counting.</b> The system now says {fmtInt(conflict.current)} (it was {fmtInt(expected)}).
          A robot or a delivery probably moved stock. Recount if you can, then save.
          <div style={{ marginTop: 8 }}><button className="btn sm" onClick={() => { setExpected(conflict.current); setConflict(null); }}>
            Use the new number ({fmtInt(conflict.current)})</button></div>
        </div>
      )}
      <div className="field"><label htmlFor="cnt">Units on the shelf</label>
        <input id="cnt" className="input num big" type="number" inputMode="numeric" min={0} value={counted}
          onChange={(e) => setCounted(e.target.value.replace(/[^0-9]/g, ""))} /></div>
      {diff !== 0 && counted !== "" && <ReasonPicker value={reason} onChange={setReason} />}
      <div className="field"><label htmlFor="note">Note (optional)</label><input id="note" className="input" value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. two boxes crushed" /></div>
      {n < bin.reserved && counted !== "" && <p className="reason">{fmtInt(bin.reserved - n)} of the units promised to orders aren't here. Saving frees those promises and the fulfillment agent finds the stock elsewhere.</p>}
      {bigDiff && <p className="reason">Differences over {rules?.approval_units} units (or {rules ? `$${rules.approval_value.toLocaleString()}` : ""}) need a manager's approval. Stock stays as it is until then.</p>}
    </Modal>
  );
}

/** Move unpromised units to another bin, in this site or another. */
export function TransferModal({ bin, onClose }: { bin: Bin; onClose: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const { data: sites } = useQuery({ queryKey: ["warehouses"], queryFn: () => api<{ id: number; code: string; online: boolean }[]>("/api/warehouses") });
  const [site, setSite] = useState(bin.warehouse_id);
  const { data: locs } = useQuery({ queryKey: ["locations", site], queryFn: () => api<LocationRow[]>(`/api/locations?warehouse_id=${site}`) });
  const [dest, setDest] = useState<number | null>(null);
  const [qty, setQty] = useState(Math.min(bin.available, 1) ? String(Math.min(bin.available, 10)) : "0");
  const [note, setNote] = useState("");
  const n = Math.max(0, parseInt(qty, 10) || 0);
  const options = useMemo(() => (locs ?? []).filter((l) => l.id !== bin.location_id)
    .map((l) => ({ ...l, room: l.capacity == null ? Infinity : l.capacity - l.load, holds: l.contents.some((c) => c.startsWith(bin.sku + " ")) }))
    .sort((a, b) => Number(b.holds) - Number(a.holds) || Number(a.load > 0) - Number(b.load > 0) || a.code.localeCompare(b.code)), [locs, bin]);
  const chosen = options.find((l) => l.id === dest);
  const problem = !n ? "Enter how many units to move." : n > bin.available ? `Only ${fmtInt(bin.available)} can move: ${fmtInt(bin.reserved)} are promised to orders.`
    : chosen && n > chosen.room ? `${chosen.code} only has room for ${fmtInt(chosen.room)} more.` : !dest ? "Pick a destination bin." : null;
  const save = useMutation({
    mutationFn: () => post<{ reference: string }>("/api/inventory/transfer", { product_id: bin.product_id, from_location_id: bin.location_id, to_location_id: dest, qty: n, note: note || undefined }),
    onSuccess: (r) => { invalidateStock(qc); toast("good", `Moved ${fmtInt(n)} × ${bin.sku}`, `${bin.warehouse} ${bin.location} → ${sites?.find((s) => s.id === site)?.code} ${chosen?.code} · ${r.reference}`); onClose(); },
    onError: (e: Error) => toast("critical", "Couldn't move the stock", e.message),
  });
  return (
    <Modal title={`Move ${bin.sku} from ${bin.warehouse} ${bin.location}`} subtitle={`${fmtInt(bin.available)} of ${fmtInt(bin.on_hand)} can move; promised units stay for their orders.`} onClose={onClose} width={520}
      footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={!!problem || save.isPending} onClick={() => save.mutate()}>Move stock</button></>}>
      <div className="grid-2">
        <div className="field"><label htmlFor="tq">Units</label><input id="tq" className="input num" type="number" inputMode="numeric" min={1} value={qty} onChange={(e) => setQty(e.target.value.replace(/[^0-9]/g, ""))} /></div>
        <div className="field"><label htmlFor="ts">To site</label>
          <select id="ts" className="input" value={site} onChange={(e) => { setSite(Number(e.target.value)); setDest(null); }}>
            {sites?.map((s) => <option key={s.id} value={s.id}>{s.code}{s.online ? "" : " (offline)"}</option>)}
          </select></div>
      </div>
      <div className="field"><label>To bin</label>
        <div className="bin-pick" role="listbox" aria-label="Destination bin">
          {options.map((l) => (
            <button type="button" key={l.id} role="option" aria-selected={dest === l.id} className={dest === l.id ? "on" : ""} disabled={l.room < 1} onClick={() => setDest(l.id)}
              title={l.contents.join(", ") || "Empty"}>
              <b className="mono">{l.code}</b>
              <span>{l.holds ? `has ${bin.sku}` : l.load ? l.contents[0]?.split(" ")[0] : "empty"}</span>
              {l.capacity != null && <span className="bar"><i style={{ width: `${Math.min(100, (l.load / Math.max(1, l.capacity)) * 100)}%` }} /></span>}
            </button>
          ))}
        </div>
      </div>
      <div className="field"><label htmlFor="tn">Note (optional)</label><input id="tn" className="input" value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. re-slotting fast movers near the dock" /></div>
      <p className="reason">{problem ?? `Moving ${fmtInt(n)} × ${bin.sku} to ${chosen?.code}.`}</p>
    </Modal>
  );
}

/** Type or scan a SKU or bin (SITE-BIN) and jump to it. USB/Bluetooth scanners type + Enter. */
export function ScanBox({ onBin }: { onBin?: (locationId: number) => void }) {
  const nav = useNavigate();
  const toast = useToast();
  const [code, setCode] = useState("");
  const [matches, setMatches] = useState<{ product_id: number; label: string }[] | null>(null);
  const go = async () => {
    if (!code.trim()) return;
    try {
      const r = await api<{ type: string; product_id?: number; location_id?: number; items?: { product_id: number; label: string }[] }>(`/api/inventory/lookup?code=${encodeURIComponent(code.trim())}`);
      if (r.type === "product") { nav(`/inventory/${r.product_id}`); setCode(""); }
      else if (r.type === "bin") { onBin ? onBin(r.location_id!) : nav(`/inventory?tab=bins&bin=${r.location_id}`); setCode(""); }
      else setMatches(r.items ?? []);
    } catch (e) { toast("warning", "Not found", (e as Error).message); }
  };
  return (
    <div className="scan" style={{ position: "relative" }}>
      <label className="search"><ScanLine /><input className="input" value={code} placeholder="Scan or type a SKU or bin" aria-label="Scan or type a SKU or bin"
        onChange={(e) => { setCode(e.target.value); setMatches(null); }} onKeyDown={(e) => e.key === "Enter" && go()} /></label>
      {matches && (
        <div className="popover" role="listbox">
          {matches.map((m) => <button key={m.product_id} role="option" aria-selected={false} onClick={() => { nav(`/inventory/${m.product_id}`); setMatches(null); setCode(""); }}>{m.label}</button>)}
        </div>
      )}
    </div>
  );
}

/** Tiny CSV parser: commas, quotes, CRLF. Good enough for spreadsheet exports. */
export function parseCsv(text: string): string[][] {
  const rows: string[][] = []; let row: string[] = [], cell = "", quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') { cell += '"'; i++; } else if (c === '"') quoted = false; else cell += c;
    } else if (c === '"') quoted = true;
    else if (c === ",") { row.push(cell); cell = ""; }
    else if (c === "\n" || c === "\r") { if (c === "\r" && text[i + 1] === "\n") i++; row.push(cell); if (row.some((x) => x.trim())) rows.push(row); row = []; cell = ""; }
    else cell += c;
  }
  row.push(cell); if (row.some((x) => x.trim())) rows.push(row);
  return rows;
}

interface ImportResult { applied: boolean; rows: { row: number; warehouse: string; location: string; sku: string; current: number; counted: number; change: number }[]; errors: { row: number; error: string }[]; changes: number; net_change: number }

/** Upload a CSV of counted quantities, preview every change, then apply. */
export function ImportModal({ onClose }: { onClose: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [rows, setRows] = useState<{ warehouse: string; location: string; sku: string; counted: number }[] | null>(null);
  const [parseError, setParseError] = useState("");
  const [preview, setPreview] = useState<ImportResult | null>(null);
  const run = useMutation({
    mutationFn: (dry: boolean) => post<ImportResult>("/api/inventory/import", { rows, dry_run: dry }),
    onSuccess: (r) => {
      if (r.applied) { invalidateStock(qc); toast("good", "Counts imported", `${r.changes} bins changed (${signed(r.net_change)} units).`); onClose(); }
      else setPreview(r);
    },
    onError: (e: Error) => toast("critical", "Import failed", e.message),
  });
  const onFile = async (f: File) => {
    setPreview(null); setParseError("");
    const table = parseCsv(await f.text());
    const head = (table[0] ?? []).map((h) => h.trim().toLowerCase());
    const col = (names: string[]) => head.findIndex((h) => names.includes(h));
    const [w, l, s, c] = [col(["warehouse", "site"]), col(["location", "bin"]), col(["sku"]), col(["counted", "on_hand", "qty", "quantity"])];
    if ([w, l, s, c].some((i) => i < 0)) { setParseError("The first row must name the columns: warehouse, location, sku, counted."); return; }
    const parsed = table.slice(1).map((r) => ({ warehouse: r[w]?.trim() ?? "", location: r[l]?.trim() ?? "", sku: r[s]?.trim() ?? "", counted: parseInt(r[c] ?? "", 10) }));
    const bad = parsed.findIndex((r) => !Number.isFinite(r.counted) || r.counted < 0);
    if (bad >= 0) { setParseError(`Row ${bad + 2}: “counted” must be a whole number of 0 or more.`); return; }
    setRows(parsed);
    run.mutate(true);
  };
  const changed = preview?.rows.filter((r) => r.change) ?? [];
  return (
    <Modal title="Import counts from CSV" subtitle="Columns: warehouse, location, sku, counted. Export “Stock per bin” for a ready-made template." onClose={onClose} width={640}
      footer={<><button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn primary" disabled={!preview || !!preview.errors.length || !changed.length || run.isPending} onClick={() => run.mutate(false)}>
          Apply {changed.length || ""} change{changed.length === 1 ? "" : "s"}</button></>}>
      <label className="drop">
        <Upload /><span>Choose a CSV file</span>
        <input type="file" accept=".csv,text/csv" className="sr-only" onChange={(e) => e.target.files?.[0] && onFile(e.target.files[0])} />
      </label>
      {parseError && <div className="error-box">{parseError}</div>}
      {preview && (
        <>
          <p>{fmtInt(preview.rows.length)} bins read · <b>{changed.length}</b> would change · net {signed(preview.net_change)} units. Nothing has changed yet.</p>
          {!!preview.errors.length && <div className="error-box"><b>Fix these rows first:</b><ul>{preview.errors.slice(0, 8).map((e) => <li key={e.row}>Row {e.row}: {e.error}</li>)}</ul></div>}
          {!!changed.length && <div className="table-wrap" style={{ maxHeight: 260 }}><table>
            <thead><tr><th>Site · bin</th><th>SKU</th><th className="r">Now</th><th className="r">Counted</th><th className="r">Change</th></tr></thead>
            <tbody>{changed.map((r) => <tr key={r.row}><td className="nowrap">{r.warehouse} · {r.location}</td><td className="mono">{r.sku}</td>
              <td className="r">{fmtInt(r.current)}</td><td className="r">{fmtInt(r.counted)}</td><td className="r"><b>{signed(r.change)}</b></td></tr>)}</tbody>
          </table></div>}
        </>
      )}
    </Modal>
  );
}

export function CountStatusPill({ c }: { c: Pick<StockCount, "status" | "variance"> }) {
  if (c.status === "open") return <Pill level="info">To count</Pill>;
  if (c.status === "awaiting_approval") return <Pill level="warning">Awaiting approval</Pill>;
  if (c.status === "rejected") return <Pill level="neutral">Rejected</Pill>;
  if (c.status === "skipped") return <Pill level="neutral">Skipped</Pill>;
  return c.variance ? <Pill level="serious">Corrected {signed(c.variance)}</Pill> : <Pill level="good">Matched</Pill>;
}

export function BinFill({ load, capacity }: { load: number; capacity: number | null }) {
  if (capacity == null) return <span className="muted">no limit</span>;
  const pct = Math.min(100, (load / Math.max(1, capacity)) * 100);
  return <span title={`${fmtInt(load)} of ${fmtInt(capacity)} units`}><span className={`bar${pct >= 95 ? " full" : ""}`}><i style={{ width: `${pct}%` }} /></span> <span className="num muted">{Math.round(pct)}%</span></span>;
}
