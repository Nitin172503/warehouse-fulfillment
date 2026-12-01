import { useState } from "react";
import type { Floor } from "../types";

const ROBOT_COLORS = ["var(--series-1)", "var(--series-2)", "var(--series-3)"];
const SEQ = ["var(--seq-0)", "var(--seq-1)", "var(--seq-2)", "var(--seq-3)", "var(--seq-4)"];
const C = 22;

/** Live floor plan: bins shaded by stock, robots with their planned route and pick stops. */
export function FloorMap({ floor, maxStock }: { floor: Floor; maxStock: number }) {
  const [tip, setTip] = useState<{ x: number; y: number; html: React.ReactNode } | null>(null);
  const W = floor.width * C, H = floor.height * C;
  const fill = (n: number) => (n <= 0 ? SEQ[0] : SEQ[Math.min(4, 1 + Math.floor((n / Math.max(1, maxStock)) * 4))]);
  const show = (e: React.MouseEvent, html: React.ReactNode) => setTip({ x: e.clientX, y: e.clientY, html });

  return (
    <div style={{ position: "relative" }} onMouseLeave={() => setTip(null)}>
      <svg className="map" viewBox={`-2 -2 ${W + 4} ${H + 4}`} role="img" aria-label={`${floor.code} floor plan`}>
        <rect x={0} y={0} width={W} height={H} rx={10} fill="var(--aisle)" stroke="var(--border)" />
        <rect x={floor.dock[0] * C + 2} y={floor.dock[1] * C + 2} width={C - 4} height={C - 4} rx={4} fill="none" stroke="var(--text-muted)" strokeDasharray="3 2" />
        <text x={floor.dock[0] * C + C / 2} y={floor.dock[1] * C + C / 2 + 4} textAnchor="middle" fontSize={10} fontWeight={700} fill="var(--text-muted)">D</text>
        {floor.bins.map((b) => (
          <rect key={b.id} x={b.x * C + 1.5} y={b.y * C + 1.5} width={C - 3} height={C - 3} rx={4} fill={b.sku ? fill(b.on_hand) : "var(--floor)"}
            onMouseMove={(e) => show(e, b.sku
              ? <><b>{b.name}</b><div className="k">{b.sku} · bin {b.code}</div>
                  <div className="row"><span className="k">On hand</span>{b.on_hand.toLocaleString()}</div>
                  <div className="row"><span className="k">Reserved</span>{b.reserved.toLocaleString()}</div></>
              : <><b>Bin {b.code}</b><div className="k">Empty</div></>)} />
        ))}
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
              <text x={cx} y={cy + 3} textAnchor="middle" fontSize={8} fontWeight={700} fill="#fff" pointerEvents="none">{num}</text>
            </g>
          );
        })}
      </svg>
      {tip && <div className="tip" style={{ left: Math.min(tip.x + 14, window.innerWidth - 240), top: tip.y + 14 }}>{tip.html}</div>}
    </div>
  );
}

export function FloorLegend() {
  return (
    <div className="legend" style={{ marginTop: 12 }}>
      <span>Bin stock<span className="ramp">{SEQ.map((c) => <i key={c} style={{ background: c }} />)}</span>empty → full</span>
      {ROBOT_COLORS.map((c, i) => <span key={c}><span className="sw" style={{ background: c, borderRadius: "50%" }} />Robot {i + 1}</span>)}
      <span>Line = planned route · square = pick stop · D = dock</span>
    </div>
  );
}
