import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { ArrowDown, ArrowLeftRight, ArrowUp, ClipboardCheck, Download, MoreHorizontal, Search, ShoppingCart, Upload } from "lucide-react";
import { api } from "../api";
import { useAuth } from "../auth";
import { BinFill, CountModal, ImportModal, ScanBox, TransferModal, reasonLabel, useInventoryMeta } from "../components/inventory";
import { ErrorBox, PageHead, Pill, Segmented, Spinner, type Level } from "../components/ui";
import { actorLabel, fmtDateTime, fmtInt, fmtMoney, timeAgo } from "../format";
import type { Bin, InventoryRow, Movement } from "../types";

export const STOCK_STATUS = { ok: <Pill level="good">Healthy</Pill>, low: <Pill level="warning">Low</Pill>, out: <Pill level="critical">Out of stock</Pill> };
type Tab = "stock" | "bins" | "movements";
type SortKey = "name" | "available" | "on_order" | "forecast_7d" | "days_of_cover" | "stock_value";

export function InventoryPage() {
  const [params, setParams] = useSearchParams();
  const tab = (params.get("tab") as Tab) || "stock";
  const { can, user } = useAuth();
  const [importing, setImporting] = useState(() => params.get("import") === "1");
  const [exportOpen, setExportOpen] = useState(false);
  const { data: inv } = useQuery({ queryKey: ["inventory"], queryFn: () => api<{ warehouses: { id: number; code: string; online: boolean }[]; items: InventoryRow[] }>("/api/inventory") });
  const set = (changes: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    Object.entries(changes).forEach(([k, v]) => (v ? next.set(k, v) : next.delete(k)));
    setParams(next, { replace: true });
  };
  const totals = inv && { value: inv.items.reduce((s, r) => s + r.stock_value, 0), low: inv.items.filter((r) => r.status !== "ok").length };

  return (
    <>
      <PageHead title="Inventory"
        subtitle={totals ? `${fmtMoney(totals.value)} of stock across ${inv!.warehouses.length} sites · ${totals.low} product${totals.low === 1 ? "" : "s"} low or out` : undefined}
        actions={<>
          <ScanBox onBin={(id) => set({ tab: "bins", bin: String(id) })} />
          {!user?.guest && <div style={{ position: "relative" }}>
            <button className="btn" onClick={() => setExportOpen((o) => !o)} aria-expanded={exportOpen}><Download />Export</button>
            {exportOpen && <div className="popover right" onMouseLeave={() => setExportOpen(false)}>
              <a href="/api/inventory/export?what=stock" onClick={() => setExportOpen(false)}>Stock per product (CSV)</a>
              <a href="/api/inventory/export?what=bins" onClick={() => setExportOpen(false)}>Stock per bin (CSV)</a>
              <a href="/api/inventory/export?what=movements" onClick={() => setExportOpen(false)}>Stock movements (CSV)</a>
            </div>}
          </div>}
          {can("manager") && <button className="btn" onClick={() => setImporting(true)}><Upload />Import counts</button>}
        </>} />
      <Alerts />
      <div className="toolbar">
        <Segmented label="View" value={tab} onChange={(v) => set({ tab: v === "stock" ? null : v, bin: null })}
          options={[{ value: "stock", label: "Stock by product" }, { value: "bins", label: "Bins" }, { value: "movements", label: "Movements" }]} />
      </div>
      {tab === "stock" && <StockTable inv={inv} params={params} set={set} />}
      {tab === "bins" && <BinsTable warehouses={inv?.warehouses ?? []} params={params} set={set} />}
      {tab === "movements" && <Movements warehouses={inv?.warehouses ?? []} params={params} set={set} />}
      {importing && <ImportModal onClose={() => setImporting(false)} />}
    </>
  );
}

function Alerts() {
  const { data } = useInventoryMeta();
  if (!data?.alerts.length) return null;
  const lvl: Record<string, Level> = { critical: "critical", serious: "serious", warning: "warning", info: "info" };
  return (
    <div className="alert-strip" role="list" aria-label="Needs attention">
      {data.alerts.slice(0, 4).map((a, i) => (
        <Link key={i} to={a.link} className="alert-card" role="listitem"><Pill level={lvl[a.level]}>{a.title}</Pill><span>{a.detail}</span></Link>
      ))}
    </div>
  );
}

interface Props { params: URLSearchParams; set: (c: Record<string, string | null>) => void }

function StockTable({ inv, params, set }: Props & { inv?: { warehouses: { id: number; code: string; online: boolean }[]; items: InventoryRow[] } }) {
  const nav = useNavigate();
  const filter = params.get("filter") ?? "all";
  const q = params.get("q") ?? "";
  const site = params.get("site") ?? "";
  const sort = (params.get("sort") as SortKey) || "days_of_cover";
  const dir = params.get("dir") === "desc" ? -1 : 1;
  const [text, setText] = useState(q);
  useEffect(() => { const t = setTimeout(() => text !== q && set({ q: text || null }), 250); return () => clearTimeout(t); }, [text]); // eslint-disable-line react-hooks/exhaustive-deps

  const value = (r: InventoryRow, k: SortKey): number | string => {
    if (k === "name") return r.name.toLowerCase();
    if (k === "available" && site) return r.warehouses[site]?.available ?? 0;
    return (r[k] as number | null) ?? Number.POSITIVE_INFINITY;
  };
  const rows = useMemo(() => (inv?.items ?? [])
    .filter((r) => filter === "all" || (filter === "low" ? r.status !== "ok" : r.status === filter))
    .filter((r) => !q || `${r.sku} ${r.name}`.toLowerCase().includes(q.toLowerCase()))
    .sort((a, b) => { const x = value(a, sort), y = value(b, sort); return (x < y ? -1 : x > y ? 1 : 0) * dir; }), [inv, filter, q, sort, dir, site]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!inv) return <Spinner />;
  const sites = inv.warehouses.filter((w) => !site || w.code === site);
  const Th = ({ k, children, right }: { k: SortKey; children: React.ReactNode; right?: boolean }) => (
    <th className={right ? "r" : undefined} aria-sort={sort === k ? (dir > 0 ? "ascending" : "descending") : "none"}>
      <button className="th-sort" onClick={() => set({ sort: k, dir: sort === k && dir > 0 ? "desc" : null })}>
        {children}{sort === k && (dir > 0 ? <ArrowUp /> : <ArrowDown />)}</button>
    </th>
  );
  return (
    <>
      <div className="toolbar">
        <Segmented label="Filter" value={filter} onChange={(v) => set({ filter: v === "all" ? null : v })}
          options={[{ value: "all", label: "All" }, { value: "low", label: "Low or out" }, { value: "out", label: "Out" }]} />
        <select className="input" style={{ width: "auto" }} value={site} onChange={(e) => set({ site: e.target.value || null })} aria-label="Site">
          <option value="">All sites</option>
          {inv.warehouses.map((w) => <option key={w.id} value={w.code}>{w.code}{w.online ? "" : " (offline)"}</option>)}
        </select>
        <span className="grow" />
        <label className="search"><Search /><input className="input" placeholder="Search product or SKU" value={text} onChange={(e) => setText(e.target.value)} aria-label="Search inventory" /></label>
      </div>
      <div className="table-wrap">
        <table>
          <thead><tr><Th k="name">Product</Th>{sites.map((w) => <th key={w.id} className="r">{w.code}{!w.online && " (offline)"}</th>)}
            {!site && <Th k="available" right>Available</Th>}<Th k="on_order" right>On order</Th><Th k="forecast_7d" right>Demand 7 d</Th>
            <Th k="days_of_cover" right>Days of cover</Th><Th k="stock_value" right>Value</Th><th>Status</th><th /></tr></thead>
          <tbody>
            {rows.length ? rows.map((r) => (
              <tr key={r.id} className="click" onClick={() => nav(`/inventory/${r.id}`)} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && nav(`/inventory/${r.id}`)}>
                <td><b>{r.name}</b><div className="mono muted sub-num">{r.sku}</div></td>
                {sites.map((w) => { const c = r.warehouses[w.code];
                  return <td key={w.id} className="r" style={{ opacity: c.online ? 1 : 0.45 }} title={`${fmtInt(c.on_hand)} on hand, ${fmtInt(c.on_hand - c.available)} promised${c.on_order ? `, ${fmtInt(c.on_order)} on order` : ""}`}>{fmtInt(c.available)}</td>; })}
                {!site && <td className="r"><b>{fmtInt(r.available)}</b>{r.reserved > 0 && <div className="muted sub-num">{fmtInt(r.reserved)} promised</div>}</td>}
                <td className="r">{r.on_order ? fmtInt(r.on_order) : <span className="muted">—</span>}</td>
                <td className="r">{fmtInt(r.forecast_7d)}</td>
                <td className="r nowrap"><span className="num">{r.days_of_cover ?? "—"} d </span><span className="bar"><i style={{ width: `${Math.min(100, ((r.days_of_cover ?? 0) / 14) * 100)}%` }} /></span></td>
                <td className="r">{fmtMoney(r.stock_value)}</td>
                <td>{STOCK_STATUS[r.status]}</td>
                <td className="r" onClick={(e) => e.stopPropagation()}><RowMenu row={r} /></td>
              </tr>
            )) : <tr className="empty-row"><td colSpan={9 + sites.length}>Nothing matches. <button className="btn sm" onClick={() => { setText(""); set({ q: null, filter: null, site: null }); }}>Clear filters</button></td></tr>}
          </tbody>
        </table>
      </div>
      <p className="muted" style={{ fontSize: 12 }}>Available = on hand minus units promised to orders. Low = less cover than the supplier lead time. Click a product for bins, history and reorder settings.</p>
    </>
  );
}

function RowMenu({ row }: { row: InventoryRow }) {
  const [open, setOpen] = useState(false);
  const nav = useNavigate();
  return (
    <div style={{ position: "relative", display: "inline-block" }}>
      <button className="btn ghost icon sm" aria-label={`Actions for ${row.sku}`} aria-expanded={open} onClick={() => setOpen((o) => !o)}><MoreHorizontal /></button>
      {open && <div className="popover right" onMouseLeave={() => setOpen(false)}>
        <button onClick={() => nav(`/inventory/${row.id}#bins`)}><ClipboardCheck />Count or move stock</button>
        <button onClick={() => nav(`/purchasing?new=${row.id}`)}><ShoppingCart />Reorder</button>
        <button onClick={() => nav(`/inventory?tab=movements&product=${row.id}`)}><ArrowLeftRight />Movements</button>
      </div>}
    </div>
  );
}

function BinsTable({ warehouses, params, set }: Props & { warehouses: { id: number; code: string }[] }) {
  const { can } = useAuth();
  const site = params.get("site") ?? warehouses[0]?.code ?? "";
  const binId = params.get("bin");
  const siteId = warehouses.find((w) => w.code === site)?.id;
  const q = (params.get("q") ?? "").toLowerCase();
  const { data, error } = useQuery({ enabled: !!siteId || !!binId, queryKey: ["bins", binId ? `loc-${binId}` : `site-${siteId}`],
    queryFn: () => api<Bin[]>(binId ? `/api/inventory/bins?location_id=${binId}` : `/api/inventory/bins?warehouse_id=${siteId}`) });
  const [counting, setCounting] = useState<Bin | null>(null);
  const [moving, setMoving] = useState<Bin | null>(null);
  const rows = (data ?? []).filter((b) => !q || `${b.location} ${b.sku} ${b.name}`.toLowerCase().includes(q));
  if (error) return <ErrorBox error={error} />;
  return (
    <>
      <div className="toolbar">
        {binId ? <><Pill level="info">Showing one scanned bin</Pill><button className="btn sm" onClick={() => set({ bin: null })}>Show all bins</button></>
          : <Segmented label="Site" value={site} onChange={(v) => set({ site: v })} options={warehouses.map((w) => ({ value: w.code, label: w.code }))} />}
        <span className="grow" />
        <label className="search"><Search /><input className="input" placeholder="Filter bins or products" defaultValue={params.get("q") ?? ""} onChange={(e) => set({ q: e.target.value || null })} aria-label="Filter bins" /></label>
      </div>
      {!data ? <Spinner /> : (
        <div className="table-wrap"><table>
          <thead><tr><th>Bin</th><th>Product</th><th className="r">On hand</th><th className="r">Promised</th><th className="r">Free to move</th><th>Bin fill</th><th>Last counted</th><th /></tr></thead>
          <tbody>{rows.length ? rows.map((b) => (
            <tr key={b.stock_id}>
              <td className="mono nowrap">{b.warehouse} · {b.location}</td>
              <td><Link to={`/inventory/${b.product_id}`}><b>{b.name}</b></Link> <span className="mono muted">{b.sku}</span></td>
              <td className="r">{fmtInt(b.on_hand)}</td><td className="r">{b.reserved ? fmtInt(b.reserved) : <span className="muted">—</span>}</td>
              <td className="r">{fmtInt(b.available)}</td>
              <td className="nowrap"><BinFill load={b.bin_load} capacity={b.capacity} /></td>
              <td className="nowrap" title={fmtDateTime(b.last_counted_at)}>{b.last_counted_at ? timeAgo(b.last_counted_at) : <span className="muted">never</span>}</td>
              <td className="r nowrap">{can("operator") && <>
                <button className="btn sm" onClick={() => setCounting(b)}>Count</button>{" "}
                <button className="btn sm" disabled={!b.available} onClick={() => setMoving(b)}>Move</button></>}</td>
            </tr>
          )) : <tr className="empty-row"><td colSpan={8}>No stock in these bins.</td></tr>}</tbody>
        </table></div>
      )}
      {counting && <CountModal bin={counting} onClose={() => setCounting(null)} />}
      {moving && <TransferModal bin={moving} onClose={() => setMoving(null)} />}
    </>
  );
}

const KINDS = [{ value: "", label: "All" }, { value: "receipt", label: "Receipts" }, { value: "pick", label: "Picks" },
  { value: "count,adjustment", label: "Counts" }, { value: "transfer", label: "Transfers" }, { value: "vision", label: "Camera fixes" }];
const KIND_LABEL: Record<string, string> = { receipt: "Receipt", pick: "Pick", count: "Count", adjustment: "Correction", transfer: "Transfer", vision: "Camera fix" };

function Movements({ warehouses, params, set }: Props & { warehouses: { id: number; code: string }[] }) {
  const kind = params.get("kind") ?? "";
  const site = params.get("site") ?? "";
  const product = params.get("product") ?? "";
  const q = params.get("q") ?? "";
  const since = params.get("since") ?? "";
  const until = params.get("until") ?? "";
  const siteId = warehouses.find((w) => w.code === site)?.id;
  const query = new URLSearchParams({ limit: "100" });
  if (kind) query.set("kind", kind);
  if (siteId) query.set("warehouse_id", String(siteId));
  if (product) query.set("product_id", product);
  if (q) query.set("q", q);
  if (since) query.set("since", since);
  if (until) query.set("until", until + "T23:59:59");
  const { data, fetchNextPage, hasNextPage, isFetchingNextPage, error } = useInfiniteQuery({
    queryKey: ["movements", query.toString()], initialPageParam: 0,
    queryFn: ({ pageParam }) => api<Movement[]>(`/api/inventory/movements?${query}${pageParam ? `&before_id=${pageParam}` : ""}`),
    getNextPageParam: (last) => (last.length === 100 ? last[last.length - 1].id : undefined),
  });
  const items = data?.pages.flat() ?? [];
  if (error) return <ErrorBox error={error} />;
  return (
    <>
      <div className="toolbar wrap">
        <Segmented label="Movement type" value={kind} onChange={(v) => set({ kind: v || null })} options={KINDS} />
        <select className="input" style={{ width: "auto" }} value={site} onChange={(e) => set({ site: e.target.value || null })} aria-label="Site">
          <option value="">All sites</option>{warehouses.map((w) => <option key={w.id} value={w.code}>{w.code}</option>)}
        </select>
        <label className="date"><span>From</span><input className="input" type="date" value={since} onChange={(e) => set({ since: e.target.value || null })} /></label>
        <label className="date"><span>To</span><input className="input" type="date" value={until} onChange={(e) => set({ until: e.target.value || null })} /></label>
        {product && <button className="btn sm" onClick={() => set({ product: null })}>Product #{product} ✕</button>}
        <span className="grow" />
        <label className="search"><Search /><input className="input" placeholder="SKU, bin, reference, note" defaultValue={q} onChange={(e) => set({ q: e.target.value || null })} aria-label="Search movements" /></label>
      </div>
      <div className="table-wrap"><table>
        <thead><tr><th>When</th><th>Product</th><th>Site · bin</th><th className="r">Change</th><th>Type</th><th>Reason · reference</th><th>By</th></tr></thead>
        <tbody>{items.length ? items.map((m) => (
          <tr key={m.id}><td className="nowrap" title={fmtDateTime(m.created_at)}>{timeAgo(m.created_at)}</td>
            <td><Link to={`/inventory/${m.product_id}`} className="mono">{m.sku}</Link></td><td className="nowrap">{m.warehouse} · {m.location}</td>
            <td className="r num" style={{ color: m.delta > 0 ? "var(--good)" : undefined }}><b>{m.delta > 0 ? "+" : ""}{fmtInt(m.delta)}</b></td>
            <td>{KIND_LABEL[m.kind] ?? m.kind}</td>
            <td>{m.reason && <Pill level="neutral">{reasonLabel(m.reason)}</Pill>} {m.reference ?? ""}{m.note && <div className="muted" style={{ fontSize: 12 }}>{m.note}</div>}</td>
            <td>{actorLabel(m.actor)}</td></tr>
        )) : <tr className="empty-row"><td colSpan={7}>{data ? "No movements match these filters." : "Loading…"}</td></tr>}</tbody></table></div>
      {hasNextPage && <div className="pager"><button className="btn" disabled={isFetchingNextPage} onClick={() => fetchNextPage()}>{isFetchingNextPage ? "Loading…" : "Load older movements"}</button></div>}
    </>
  );
}
