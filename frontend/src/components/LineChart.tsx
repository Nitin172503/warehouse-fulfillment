import { useLayoutEffect, useRef, useState } from "react";

export interface Series { name: string; color: string; values: (number | null)[]; dash?: boolean }

const niceStep = (raw: number) => {
  const p = 10 ** Math.floor(Math.log10(raw || 1)), f = raw / p;
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * p;
};
const fmt = (v: number) => (Math.abs(v - Math.round(v)) < 1e-9 ? v.toLocaleString() : v.toFixed(1));

/** One y-axis line chart with a crosshair tooltip and optional shaded band. */
export function LineChart({ labels, series, band, splitAt, height = 240, splitLabel = "today" }: {
  labels: string[]; series: Series[]; band?: { lo: (number | null)[]; hi: (number | null)[] }; splitAt?: number; height?: number; splitLabel?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(600);
  const [hover, setHover] = useState<{ i: number; x: number; y: number } | null>(null);

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setWidth(Math.max(280, e.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const n = labels.length;
  if (!n) return <div className="chart"><div className="empty">No data yet.</div></div>;
  const W = width, H = height, m = { l: 44, r: 14, t: 12, b: 26 };
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  const all = series.flatMap((s) => s.values.filter((v): v is number => v != null)).concat(band ? band.hi.filter((v): v is number => v != null) : []);
  const maxV = Math.max(1, ...all), step = Math.max(1, niceStep(maxV / 4)), top = Math.ceil(maxV / step) * step;  // whole-unit ticks
  const x = (i: number) => m.l + (n === 1 ? iw / 2 : (i / (n - 1)) * iw);
  const y = (v: number) => m.t + ih - (v / top) * ih;
  const every = Math.max(1, Math.ceil(n / Math.max(2, Math.floor(iw / 70))));
  const ticks: number[] = [];
  for (let v = 0; v <= top + 1e-9; v += step) ticks.push(v);

  const segments = (vals: (number | null)[]) => {
    const segs: string[][] = []; let cur: string[] = [];
    vals.forEach((v, i) => { if (v == null) { if (cur.length) segs.push(cur); cur = []; } else cur.push(`${x(i)},${y(v)}`); });
    if (cur.length) segs.push(cur);
    return segs;
  };
  const bandIdx = band ? band.lo.map((v, i) => (v == null ? -1 : i)).filter((i) => i >= 0) : [];

  const onMove = (e: React.MouseEvent<SVGRectElement>) => {
    const r = (e.currentTarget.ownerSVGElement as SVGSVGElement).getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    const i = Math.max(0, Math.min(n - 1, Math.round(((px - m.l) / iw) * (n - 1))));
    setHover({ i, x: e.clientX, y: e.clientY });
  };

  return (
    <div className="chart" ref={ref} style={{ position: "relative" }}>
      <svg viewBox={`0 0 ${W} ${H}`} style={{ height: H }} role="img" aria-label={series.map((s) => s.name).join(" and ")}>
        {ticks.map((v) => (
          <g key={v}>
            <line x1={m.l} x2={W - m.r} y1={y(v)} y2={y(v)} stroke="var(--grid)" />
            <text x={m.l - 8} y={y(v) + 4} textAnchor="end" fontSize={11} fill="var(--text-muted)">{v.toLocaleString()}</text>
          </g>
        ))}
        {labels.map((l, i) => (i % every === 0 || i === n - 1) && (
          <text key={i} x={x(i)} y={H - 6} textAnchor="middle" fontSize={11} fill="var(--text-muted)">{l}</text>
        ))}
        {splitAt != null && (
          <g><line x1={x(splitAt)} x2={x(splitAt)} y1={m.t} y2={m.t + ih} stroke="var(--text-muted)" strokeDasharray="2 3" />
            <text x={x(splitAt) + 5} y={m.t + 10} fontSize={11} fill="var(--text-muted)">{splitLabel}</text></g>
        )}
        {band && bandIdx.length > 1 && (
          <polygon fill="var(--series-1)" opacity={0.14}
            points={[...bandIdx.map((i) => `${x(i)},${y(band.hi[i]!)}`), ...[...bandIdx].reverse().map((i) => `${x(i)},${y(band.lo[i]!)}`)].join(" ")} />
        )}
        {series.map((s) => segments(s.values).map((seg, k) => (
          <polyline key={s.name + k} points={seg.join(" ")} fill="none" stroke={s.color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" strokeDasharray={s.dash ? "5 4" : undefined} />
        )))}
        {hover && (
          <g>
            <line x1={x(hover.i)} x2={x(hover.i)} y1={m.t} y2={m.t + ih} stroke="var(--text-muted)" />
            {series.map((s) => s.values[hover.i] != null && (
              <circle key={s.name} cx={x(hover.i)} cy={y(s.values[hover.i]!)} r={4.5} fill={s.color} stroke="var(--surface-1)" strokeWidth={2} />
            ))}
          </g>
        )}
        <rect x={m.l} y={m.t} width={iw} height={ih} fill="transparent" onMouseMove={onMove} onMouseLeave={() => setHover(null)} />
      </svg>
      {hover && (
        <div className="tip" style={{ left: Math.min(hover.x + 14, window.innerWidth - 220), top: hover.y + 14 }}>
          <b>{labels[hover.i]}</b>
          {series.map((s) => s.values[hover.i] != null && (
            <div className="row" key={s.name}><span><span className="dot" style={{ background: s.color }} />{s.name}</span><b>{fmt(s.values[hover.i]!)}</b></div>
          ))}
          {band && band.lo[hover.i] != null && series.filter((s) => s.values[hover.i] != null).length === 1 && (
            <div className="row"><span className="k">95% range</span>{fmt(band.lo[hover.i]!)}–{fmt(band.hi[hover.i]!)}</div>
          )}
        </div>
      )}
    </div>
  );
}
