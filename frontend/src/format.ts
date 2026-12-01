import type { Role } from "./types";

const RANK: Record<Role, number> = { viewer: 0, operator: 1, manager: 2, admin: 3 };
export const atLeast = (role: Role | undefined, min: Role) => !!role && RANK[role] >= RANK[min];

/** 34,529 → "34.5k", 1,050,000 → "1.05M"; small numbers unchanged. Pair with the exact value in a title. */
export function fmtCompact(n: number | null | undefined): string {
  if (n == null) return "–";
  const a = Math.abs(n);
  if (a < 10_000) return Math.round(n).toLocaleString();
  if (a < 1_000_000) return `${(n / 1000).toFixed(a < 100_000 ? 1 : 0)}k`;
  return `${(n / 1_000_000).toFixed(a < 10_000_000 ? 2 : 1)}M`;
}

export const fmtInt = (n: number | null | undefined) => (n == null ? "–" : Math.round(n).toLocaleString());
export const fmtMoney = (n: number) =>
  n >= 1_000_000 ? `$${(n / 1_000_000).toFixed(2)}M` : n >= 10_000 ? `$${Math.round(n / 1000)}k` : `$${n.toLocaleString(undefined, { maximumFractionDigits: 0 })}`;

export function fmtDuration(seconds: number | null | undefined): string {
  if (seconds == null) return "–";
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const m = Math.round(seconds / 60);
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  return h < 48 ? `${h} h ${m % 60} min` : `${Math.round(h / 24)} days`;
}

export function timeAgo(iso: string | null | undefined): string {
  if (!iso) return "–";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export const fmtDateTime = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "–";

export const fmtDay = (iso: string) => new Date(iso + "T00:00:00").toLocaleDateString(undefined, { month: "short", day: "numeric" });

/** "agent:fulfillment" → "Fulfillment agent", "user:a@b.com" → "a@b.com" */
export function actorLabel(actor: string): string {
  const [kind, rest = ""] = actor.split(":", 2);
  if (kind === "user") return rest;
  if (kind === "agent") return `${rest.replace(/-/g, " ").replace(/^\w/, (c) => c.toUpperCase())} agent`;
  if (kind === "robot") return `Robot ${rest}`;
  if (kind === "camera") return `Camera ${rest}`;
  if (kind === "demo") return "Demo customer";
  return actor;
}
