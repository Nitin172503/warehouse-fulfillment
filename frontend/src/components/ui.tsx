import { useEffect, useRef, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { AlertTriangle, CheckCircle2, Circle, Info, X, XCircle } from "lucide-react";
import type { OrderStatus } from "../types";

export type Level = "good" | "warning" | "serious" | "critical" | "info" | "neutral";

const LEVEL_ICON: Record<Level, ReactNode> = {
  good: <CheckCircle2 color="var(--good)" />,
  warning: <AlertTriangle color="var(--warning)" />,
  serious: <AlertTriangle color="var(--serious)" />,
  critical: <XCircle color="var(--critical)" />,
  info: <Info color="var(--accent)" />,
  neutral: <Circle color="var(--text-muted)" />,
};

/** Status is always icon + text, never colour alone. */
export function Pill({ level, children }: { level: Level; children: ReactNode }) {
  return <span className={`pill ${level}`}>{LEVEL_ICON[level]}{children}</span>;
}

const ORDER_STATUS: Record<OrderStatus, [Level, string]> = {
  allocated: ["info", "Allocated"], picking: ["info", "Picking"], backordered: ["warning", "Backordered"],
  picked: ["good", "Ready to ship"], shipped: ["good", "Shipped"], cancelled: ["neutral", "Cancelled"],
};
export function OrderStatusPill({ status }: { status: OrderStatus }) {
  const [lvl, text] = ORDER_STATUS[status] ?? ["neutral", status];
  return <Pill level={lvl}>{text}</Pill>;
}

export function PageHead({ title, subtitle, actions }: { title: string; subtitle?: string; actions?: ReactNode }) {
  useEffect(() => { document.title = `${title} · Warehouse Control`; }, [title]);
  return (
    <div className="page-head">
      <div><h1>{title}</h1>{subtitle && <p>{subtitle}</p>}</div>
      {actions && <div className="actions">{actions}</div>}
    </div>
  );
}

export function Kpi({ label, value, sub, icon, href }: { label: string; value: ReactNode; sub?: ReactNode; icon?: ReactNode; href?: string }) {
  const inner = (
    <>
      <div className="label">{icon}{label}</div>
      <div className="value num">{value}</div>
      {sub != null && <div className="sub">{sub}</div>}
    </>
  );
  return href ? <Link className="card kpi" to={href}>{inner}</Link> : <div className="card kpi">{inner}</div>;
}

export function Spinner({ label = "Loading…" }: { label?: string }) {
  return <div className="center"><div><div className="spinner" style={{ margin: "0 auto 10px" }} />{label}</div></div>;
}

export function ErrorBox({ error }: { error: unknown }) {
  if (!error) return null;
  return <div className="error-box" role="alert"><b>Something went wrong.</b> {error instanceof Error ? error.message : String(error)}</div>;
}

function useEscape(onClose: () => void) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
}

export function Modal({ title, subtitle, onClose, children, footer, width }:
  { title: string; subtitle?: string; onClose: () => void; children: ReactNode; footer?: ReactNode; width?: number }) {
  useEscape(onClose);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => { ref.current?.querySelector<HTMLElement>("input, select, textarea, button")?.focus(); }, []);
  return (
    <>
      <div className="scrim" onClick={onClose} />
      <div className="modal" role="dialog" aria-modal="true" aria-label={title} ref={ref} style={width ? ({ "--w": `${width}px` } as React.CSSProperties) : undefined}>
        <header><h3>{title}</h3>{subtitle && <p>{subtitle}</p>}</header>
        <div className="body">{children}</div>
        {footer && <footer>{footer}</footer>}
      </div>
    </>
  );
}

export function Drawer({ title, badge, onClose, children, footer }:
  { title: ReactNode; badge?: ReactNode; onClose: () => void; children: ReactNode; footer?: ReactNode }) {
  useEscape(onClose);
  return (
    <>
      <div className="scrim" onClick={onClose} />
      <aside className="drawer" role="dialog" aria-modal="true">
        <header><h3>{title}</h3>{badge}<button className="btn ghost icon" style={{ marginLeft: "auto" }} onClick={onClose} aria-label="Close"><X /></button></header>
        <div className="body">{children}</div>
        {footer && <footer>{footer}</footer>}
      </aside>
    </>
  );
}

export function Segmented<T extends string>({ value, onChange, options, label }:
  { value: T; onChange: (v: T) => void; options: { value: T; label: ReactNode }[]; label: string }) {
  return (
    <div className="seg" role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={o.value === value} onClick={() => onChange(o.value)}>{o.label}</button>
      ))}
    </div>
  );
}

export function QtyInput({ value, onChange, min = 1, max = 9999 }: { value: number; onChange: (n: number) => void; min?: number; max?: number }) {
  const clamp = (n: number) => Math.max(min, Math.min(max, Number.isFinite(n) ? n : min));
  return (
    <div className="qty">
      <button type="button" aria-label="Less" onClick={() => onChange(clamp(value - 1))}>−</button>
      <input type="number" min={min} max={max} value={value} aria-label="Quantity" onChange={(e) => onChange(clamp(parseInt(e.target.value, 10)))} />
      <button type="button" aria-label="More" onClick={() => onChange(clamp(value + 1))}>+</button>
    </div>
  );
}
