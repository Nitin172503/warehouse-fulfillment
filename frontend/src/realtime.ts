import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

/** Which cached queries each server event makes stale. */
const INVALIDATES: Record<string, string[]> = {
  order: ["orders", "order", "dashboard", "home"],
  stock: ["lots", "shrink", "inventory", "bins", "floor", "products", "movements", "dashboard", "product-detail", "inventory-alerts", "locations"],
  users: ["users", "dashboard"],
  settings: ["auth-config", "role-labels"],
  count: ["shrink", "counts", "inventory-alerts", "dashboard", "product-detail", "home"],
  job: ["floor", "warehouses", "dashboard", "order"],
  robot: ["floor", "warehouses"],
  warehouse: ["warehouses", "floor", "dashboard", "inventory"],
  purchase_order: ["shrink", "purchase-orders", "dashboard", "inventory", "suggestions"],
  activity: ["activity", "order", "dashboard", "notifications", "home"],
  forecast: ["forecast", "suggestions", "inventory"],
  vision: ["vision", "floor"],
  return: ["shrink", "returns", "order", "dashboard"],
};

/**
 * Keeps one WebSocket open to /api/ws and turns server events into React Query invalidations,
 * batched so a burst of events costs one refetch per screen. Reconnects with backoff.
 */
export function useLiveUpdates(enabled: boolean): boolean {
  const qc = useQueryClient();
  const [connected, setConnected] = useState(false);

  useEffect(() => {
    if (!enabled) return;
    let ws: WebSocket | null = null, retry = 0, closed = false;
    let pending = new Set<string>(), timer: number | undefined, ping: number | undefined, reconnect: number | undefined;

    const flush = () => {
      timer = undefined;
      const keys = pending;
      pending = new Set();
      keys.forEach((k) => qc.invalidateQueries({ queryKey: [k] }));
    };

    const open = () => {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${location.host}/api/ws`);
      ws.onopen = () => {
        retry = 0;
        setConnected(true);
        qc.invalidateQueries(); // catch up on anything missed while disconnected
        ping = window.setInterval(() => ws?.readyState === WebSocket.OPEN && ws.send("ping"), 25_000);
      };
      ws.onmessage = (e) => {
        try {
          const { events } = JSON.parse(e.data) as { events: { type: string }[] };
          events.forEach((ev) => (INVALIDATES[ev.type] ?? []).forEach((k) => pending.add(k)));
          if (!timer) timer = window.setTimeout(flush, 400);
        } catch { /* ignore malformed */ }
      };
      ws.onclose = (e) => {
        setConnected(false);
        window.clearInterval(ping);
        if (closed || e.code === 4401) return;
        reconnect = window.setTimeout(open, Math.min(15_000, 1000 * 2 ** retry++));
      };
    };
    open();
    return () => {
      closed = true;
      window.clearTimeout(timer);
      window.clearTimeout(reconnect);
      window.clearInterval(ping);
      ws?.close();
    };
  }, [enabled, qc]);

  return connected;
}
