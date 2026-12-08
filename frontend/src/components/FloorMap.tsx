import { useEffect, useRef, useState } from "react";
import type { Floor } from "../types";

const ROBOT_COLORS = ["var(--series-1)", "var(--series-2)", "var(--series-3)"];
const SEQ = ["var(--seq-0)", "var(--seq-1)", "var(--seq-2)", "var(--seq-3)", "var(--seq-4)"];
const C = 22;
export type MapMode = "stock" | "picks" | "counted";
type Bin = Floor["bins"][number];

const daysSince = (iso: string | null) => (iso ? (Date.now() - new Date(iso).getTime()) / 86_400_000 : Infinity);

/** Colour for a bin in the chosen mode. Darker/stronger = more stock, more picks, or longer since counted. */
function shade(b: Bin, mode: MapMode, max: number): string {
  if (!b.sku) return "var(--floor)";
  if (mode === "stock") return b.on_hand <= 0 ? SEQ[0] : SEQ[Math.min(4, 1 + Math.floor((b.on_hand / Math.max(1, max)) * 4))];
  if (mode === "picks") return b.picks_7d <= 0 ? SEQ[0] : SEQ[Math.min(4, 1 + Math.floor((b.picks_7d / Math.max(1, max)) * 4))];
  const d = daysSince(b.last_counted_at);
  return d < 7 ? "var(--good-soft)" : d < 30 ? "var(--warning-soft)" : "var(--serious)";
}

/** Remembers where each robot has been over the last few refreshes, to draw a fading trail. */
function useTrails(floor: Floor, keep = 14) {
  const trails = useRef(new Map<number, [number, number][]>());
  useEffect(() => {
    for (const r of floor.robots) {
      const t = trails.current.get(r.id) ?? [];
      const last = t[t.length - 1];
      if (!last || last[0] !== r.x || last[1] !== r.y) t.push([r.x, r.y]);
      if (r.status !== "picking" && t.length > 1) t.splice(0, t.length - 1);  // parked: reset the trail
      trails.current.set(r.id, t.slice(-keep));
    }
  }, [floor]);
  return trails.current;
}

/** Live floor plan: bins coloured by stock, picks or count age; robots with route, stops and trail. */
export function FloorMap({ floor, maxStock, mode = "stock", onBin, large = false, selected }:
  { floor: Floor; maxStock: number; mode?: MapMode; onBin?: (b: Bin) => void; large?: boolean; selected?: number | null }) {
  const [tip, setTip] = useState<{ x: number; y: number; html: React.ReactNode } | null>(null);
  const trails = useTrails(floor);
  const W = floor.width * C, H = floor.height * C;
  const max = mode === "picks" ? Math.max(1, ...floor.bins.map((b) => b.picks_7d)) : maxStock;
  const show = (e: React.MouseEvent, html: React.ReactNode) => setTip({ x: e.clientX, y: e.clientY, html });
  const binTip = (b: Bin) => b.sku
    ? <><b>{b.name}</b><div className="k">{b.sku} · bin {b.code}</div>
        <div className="row"><span className="k">On hand</span>{b.on_hand.toLocaleString()}</div>
        <div className="row"><span className="k">Reserved</span>{b.reserved.toLocaleString()}</div>
        <div className="row"><span className="k">Picked (7 d)</span>{b.picks_7d.toLocaleString()}</div>
        <div className="row"><span className="k">Counted</span>{b.last_counted_at ? `${Math.floor(daysSince(b.last_counted_at))} d ago` : "never"}</div>
        {onBin && <div className="k" style={{ marginTop: 4 }}>Click for details</div>}</>
    : <><b>Bin {b.code}</b><div className="k">Empty</div></>;

  return (
    <div style={{ position: "relative" }} onMouseLeave={() => setTip(null)}>
      <svg className={`map${large ? " large" : ""}`} viewBox={`-2 -2 ${W + 4} ${H + 4}`} role="img" aria-label={`${floor.code} floor plan`}>
        <rect x={0} y={0} width={W} height={H} rx={10} fill="var(--aisle)" stroke="var(--border)" />
        <rect x={floor.dock[0] * C + 2} y={floor.dock[1] * C + 2} width={C - 4} height={C - 4} rx={4} fill="none" stroke="var(--text-muted)" strokeDasharray="3 2" />
        <text x={floor.dock[0] * C + C / 2} y={floor.dock[1] * C + C / 2 + 4} textAnchor="middle" fontSize={10} fontWeight={700} fill="var(--text-muted)">D</text>
        {floor.bins.map((b) => (
          <rect key={b.id} x={b.x * C + 1.5} y={b.y * C + 1.5} width={C - 3} height={C - 3} rx={4} fill={shade(b, mode, max)}
            stroke={selected === b.id ? "var(--text-primary)" : "none"} strokeWidth={2}
            style={onBin ? { cursor: "pointer" } : undefined} tabIndex={onBin ? 0 : undefined} role={onBin ? "button" : undefined}
            aria-label={onBin ? `Bin ${b.code}${b.sku ? `, ${b.name}, ${b.on_hand} on hand` : ", empty"}` : undefined}
            onClick={onBin ? () => onBin(b) : undefined} onKeyDown={onBin ? (e) => (e.key === "Enter" || e.key === " ") && onBin(b) : undefined}
            onMouseMove={(e) => show(e, binTip(b))} />
        ))}
        {floor.robots.map((r, i) => {
          const trail = trails.get(r.id) ?? [];
          return trail.length > 1 && (
            <polyline key={`trail-${r.id}`} points={trail.map(([x, y]) => `${x * C + C / 2},${y * C + C / 2}`).join(" ")}
              fill="none" stroke={ROBOT_COLORS[i % 3]} strokeWidth={4} strokeLinecap="round" strokeLinejoin="round" opacity={0.18} />
          );
        })}
        {floor.robots.map((r, i) => (
          <g key={`route-${r.id}`}>
            {r.route.length > 0 && (
              <polyline points={[[r.x, r.y], ...r.route].map(([x, y]) => `${x * C + C / 2},${y * C + C / 2}`).join(" ")}
                fill="none" stroke={ROBOT_COLORS[i % 3]} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" opacity={0.75} />
            )}
            {r.stops.map(([x, y], k) => (
              <rect key={k} x={x * C + C / 2 - 4} y={y * C + C / 2 - 4} width={8} height={8} rx={2} fill={ROBOT_COLORS[i % 3]} stroke="var(--surface-1)" strokeWidth={2} />
            ))}
          </g>
        ))}
        {floor.robots.map((r, i) => {
          // robots sharing a cell (usually parked at the dock) fan out instead of stacking
          const group = floor.robots.filter((q) => q.x === r.x && q.y === r.y);
          const k = group.indexOf(r);
          const fan = group.length === 1 ? [0, 0] : [[-6, -5], [6, -5], [0, 6], [0, 0]][k % 4];
          const cx = r.x * C + C / 2 + fan[0], cy = r.y * C + C / 2 + fan[1];
          const num = Number(r.code.split("-R").pop()) || i + 1;
          const label = { idle: "Idle at dock", picking: "Picking", charging: "Charging", offline: "Offline" }[r.status] ?? r.status;
          return (
            <g key={r.id} onMouseMove={(e) => show(e, <><b>{r.code}</b>
              <div className="row"><span className="k">Status</span>{label}</div>
              <div className="row"><span className="k">Order</span>{r.order ?? "—"}</div>
              <div className="row"><span className="k">Battery</span>{r.battery}%</div></>)}>
              <circle cx={cx} cy={cy} r={12} fill="transparent" />
              <circle cx={cx} cy={cy} r={6.5} fill={ROBOT_COLORS[i % 3]} stroke="var(--surface-1)" strokeWidth={1.5} />
              <text x={cx} y={cy + 3} textAnchor="middle" fontSize={8} fontWeight={800} fill="#0a0a0b" pointerEvents="none">{num}</text>
              {large && r.order && (
                <g pointerEvents="none">
                  <rect x={cx + 8} y={cy - 16} width={r.order.length * 4.6 + 8} height={12} rx={3} fill="var(--surface-1)" stroke={ROBOT_COLORS[i % 3]} strokeWidth={1} />
                  <text x={cx + 12} y={cy - 7} fontSize={7.5} fontWeight={600} fill="var(--text-primary)">{r.order}</text>
                </g>
              )}
            </g>
          );
        })}
      </svg>
      {tip && <div className="tip" style={{ left: Math.min(tip.x + 14, window.innerWidth - 240), top: tip.y + 14 }}>{tip.html}</div>}
    </div>
  );
}

export function FloorLegend({ mode = "stock" }: { mode?: MapMode }) {
  return (
    <div className="legend" style={{ marginTop: 12 }}>
      {mode === "counted"
        ? <span>Last counted: <span className="sw" style={{ background: "var(--good-soft)" }} />this week <span className="sw" style={{ background: "var(--warning-soft)" }} />this month <span className="sw" style={{ background: "var(--serious)" }} />older or never</span>
        : <span>{mode === "picks" ? "Picks (7 days)" : "Bin stock"}<span className="ramp">{SEQ.map((c) => <i key={c} style={{ background: c }} />)}</span>{mode === "picks" ? "none → most" : "empty → full"}</span>}
      {ROBOT_COLORS.map((c, i) => <span key={c}><span className="sw" style={{ background: c, borderRadius: "50%" }} />Robot {i + 1}</span>)}
      <span>Line = planned route · faint line = trail · square = pick stop · D = dock</span>
    </div>
  );
}
