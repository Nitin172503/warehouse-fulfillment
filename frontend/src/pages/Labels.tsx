import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Printer } from "lucide-react";
import { api } from "../api";
import { Barcode } from "../components/Barcode";
import { PageHead, Segmented, Spinner } from "../components/ui";
import type { LocationRow, Product, Warehouse } from "../types";

/** Printable barcode labels for bins (SITE-BIN) and products (SKU). They scan straight into the Scanner. */
export function LabelsPage() {
  const [kind, setKind] = useState<"bins" | "products">("bins");
  const { data: whs } = useQuery({ queryKey: ["warehouses"], queryFn: () => api<Warehouse[]>("/api/warehouses") });
  const [site, setSite] = useState<number | null>(null);
  const siteId = site ?? whs?.[0]?.id;
  const { data: locs } = useQuery({ enabled: kind === "bins" && !!siteId, queryKey: ["locations", siteId], queryFn: () => api<LocationRow[]>(`/api/locations?warehouse_id=${siteId}`) });
  const { data: products } = useQuery({ enabled: kind === "products", queryKey: ["products"], queryFn: () => api<Product[]>("/api/products") });
  const [onlyStocked, setOnlyStocked] = useState(true);
  const code = whs?.find((w) => w.id === siteId)?.code ?? "";
  const labels = useMemo(() => kind === "bins"
    ? (locs ?? []).filter((l) => !onlyStocked || l.load > 0).map((l) => ({ value: `${code}-${l.code}`, title: `${code} · ${l.code}`, sub: l.contents.map((c) => c.split(" ×")[0]).join(", ") || "Empty bin" }))
    : (products ?? []).map((p) => ({ value: p.sku, title: p.name, sub: p.sku })), [kind, locs, products, code, onlyStocked]);
  return (
    <>
      <PageHead title="Labels" subtitle="Print barcode labels for shelves and products. The Scanner reads them with a phone camera or any barcode scanner."
        actions={<button className="btn primary no-print" onClick={() => window.print()} disabled={!labels.length}><Printer />Print {labels.length} labels</button>} />
      <div className="toolbar no-print">
        <Segmented label="Label type" value={kind} onChange={setKind} options={[{ value: "bins", label: "Bin labels" }, { value: "products", label: "Product labels" }]} />
        {kind === "bins" && <>
          <Segmented label="Site" value={String(siteId ?? "")} onChange={(v) => setSite(Number(v))} options={(whs ?? []).map((w) => ({ value: String(w.id), label: w.code }))} />
          <label className="chk"><input type="checkbox" checked={onlyStocked} onChange={(e) => setOnlyStocked(e.target.checked)} /> Only bins with stock</label>
        </>}
      </div>
      {!whs || (kind === "bins" ? !locs : !products) ? <Spinner /> : (
        <div className="label-sheet">
          {labels.map((l) => (
            <div key={l.value} className="barcode-label">
              <b>{l.title}</b>
              <Barcode value={l.value} />
              <span>{l.sub}</span>
            </div>
          ))}
        </div>
      )}
    </>
  );
}
