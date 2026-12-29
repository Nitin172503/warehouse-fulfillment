import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Box, CornerDownLeft, FileText, MapPin, Search, ShoppingCart, User as UserIcon, Zap } from "lucide-react";
import { api } from "../api";
import { useAuth } from "../auth";
import type { Role, SearchResults } from "../types";

interface Item { key: string; label: string; sub?: string; link: string; group: string; icon: React.ReactNode }

const PAGES: { label: string; link: string; role: Role; words?: string }[] = [
  { label: "Dashboard", link: "/", role: "viewer", words: "home overview" },
  { label: "Orders", link: "/orders", role: "viewer" },
  { label: "Customers", link: "/customers", role: "viewer", words: "client address buyer" },
  { label: "Inventory", link: "/inventory", role: "viewer", words: "stock" },
  { label: "Stock counts", link: "/counts", role: "viewer", words: "cycle count" },
  { label: "Warehouses & robots", link: "/warehouses", role: "viewer", words: "floor map sites" },
  { label: "Purchase orders", link: "/purchasing", role: "viewer", words: "po supplier" },
  { label: "Receiving", link: "/receiving", role: "viewer", words: "inbound delivery dock arrivals put away damaged" },
  { label: "Returns", link: "/returns", role: "viewer", words: "rma refund customer send back restock scrap" },
  { label: "Forecasting", link: "/forecasting", role: "viewer", words: "demand" },
  { label: "Products", link: "/products", role: "viewer", words: "catalog sku" },
  { label: "Labels", link: "/labels", role: "viewer", words: "barcode print sticker qr" },
  { label: "Reports", link: "/reports", role: "viewer", words: "analytics pdf csv export accuracy value" },
  { label: "Expiry dates", link: "/expiry", role: "viewer", words: "lot batch expiry expired best before use by fefo write off" },
  { label: "Shrink report", link: "/shrink", role: "viewer", words: "loss lost missing damaged stolen theft variance write-off" },
  { label: "Backup & export", link: "/backup", role: "manager", words: "backup download export csv excel xlsx zip copy data" },
  { label: "Integrations", link: "/integrations", role: "manager", words: "robots cameras forecasting agents scanner email database simulator status" },
  { label: "Activity log", link: "/activity", role: "viewer", words: "audit history" },
  { label: "Help", link: "/help", role: "viewer", words: "how to guide manual instructions faq support" },
  { label: "Account", link: "/account", role: "viewer", words: "password profile" },
  { label: "Users", link: "/users", role: "admin", words: "people team invite" },
  { label: "Settings", link: "/settings", role: "admin", words: "rules roles" },
];
const MEMBERS_ONLY = ["/customers", "/account"]; // not shown to guests
const ACTIONS: { label: string; link: string; role: Role }[] = [
  { label: "New order", link: "/orders?new=1", role: "operator" },
  { label: "New customer", link: "/customers?new=1", role: "operator" },
  { label: "New purchase order", link: "/purchasing?new=0", role: "operator" },
  { label: "New return", link: "/returns?order=0", role: "operator" },
  { label: "Count a bin", link: "/counts", role: "operator" },
  { label: "Import counts from CSV", link: "/inventory?import=1", role: "manager" },
  { label: "Invite someone", link: "/users?add=1", role: "admin" },
];

/** Cmd/Ctrl+K: jump to any page, action, order, product, bin or person. */
export function CommandPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const nav = useNavigate();
  const { can, user } = useAuth();
  const [q, setQ] = useState("");
  const [term, setTerm] = useState("");
  const [sel, setSel] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => { if (open) { setQ(""); setTerm(""); setSel(0); } }, [open]);
  useEffect(() => { const t = setTimeout(() => setTerm(q.trim()), 180); return () => clearTimeout(t); }, [q]);
  const { data } = useQuery({ queryKey: ["search", term], enabled: open && term.length > 0, staleTime: 10_000,
    queryFn: () => api<SearchResults>(`/api/search?q=${encodeURIComponent(term)}`) });

  const items = useMemo<Item[]>(() => {
    const t = q.trim().toLowerCase();
    const match = (s: string) => !t || s.toLowerCase().includes(t);
    const pages = PAGES.filter((p) => can(p.role) && !(user?.guest && MEMBERS_ONLY.includes(p.link)) && match(`${p.label} ${p.words ?? ""}`))
      .map((p) => ({ key: `p${p.link}`, label: p.label, link: p.link, group: "Pages", icon: <FileText /> }));
    const actions = ACTIONS.filter((a) => can(a.role) && match(a.label))
      .map((a) => ({ key: `a${a.label}`, label: a.label, link: a.link, group: "Actions", icon: <Zap /> }));
    const hits: Item[] = data && t ? [
      ...data.orders.map((h) => ({ key: `o${h.id}`, label: h.label, sub: h.sub, link: h.link, group: "Orders", icon: <ShoppingCart /> })),
      ...data.products.map((h) => ({ key: `r${h.id}`, label: h.label, sub: h.sub, link: h.link, group: "Products", icon: <Box /> })),
      ...data.bins.map((h) => ({ key: `b${h.id}`, label: h.label, sub: h.sub, link: h.link, group: "Bins", icon: <MapPin /> })),
      ...data.people.map((h) => ({ key: `u${h.id}`, label: h.label, sub: h.sub, link: h.link, group: "People", icon: <UserIcon /> })),
    ] : [];
    return [...hits, ...actions, ...pages].slice(0, 24);
  }, [q, data, can, user]);
  useEffect(() => setSel(0), [items.length]);

  if (!open) return null;
  const go = (it?: Item) => { if (!it) return; onClose(); nav(it.link); };
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setSel((s) => Math.min(items.length - 1, s + 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setSel((s) => Math.max(0, s - 1)); }
    else if (e.key === "Enter") { e.preventDefault(); go(items[sel]); }
    else if (e.key === "Escape") onClose();
  };
  let lastGroup = "";
  return (
    <>
      <div className="scrim" onClick={onClose} />
      <div className="palette" role="dialog" aria-modal="true" aria-label="Search">
        <label className="palette-input"><Search />
          <input ref={input} autoFocus value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={onKey} placeholder="Search orders, products, bins, pages…"
            aria-label="Search" aria-controls="palette-list" aria-activedescendant={items[sel] ? `pi-${items[sel].key}` : undefined} />
          <kbd>esc</kbd></label>
        <ul id="palette-list" role="listbox" className="palette-list">
          {items.map((it, i) => {
            const head = it.group !== lastGroup ? (lastGroup = it.group) : null;
            return (
              <li key={it.key} role="presentation">
                {head && <div className="palette-group">{head}</div>}
                <button id={`pi-${it.key}`} role="option" aria-selected={i === sel} className={i === sel ? "on" : ""} onMouseMove={() => setSel(i)} onClick={() => go(it)}>
                  {it.icon}<span className="l">{it.label}</span>{it.sub && <span className="s">{it.sub}</span>}
                  {i === sel ? <CornerDownLeft className="go" /> : <ArrowRight className="go dim" />}
                </button>
              </li>
            );
          })}
          {!items.length && <li className="palette-empty">{term ? "Nothing found." : "Type to search."}</li>}
        </ul>
        <div className="palette-foot"><span><kbd>↑</kbd><kbd>↓</kbd> move</span><span><kbd>↵</kbd> open</span><span><kbd>⌘</kbd><kbd>K</kbd> anywhere</span></div>
      </div>
    </>
  );
}
