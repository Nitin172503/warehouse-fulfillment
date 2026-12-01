import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Bell } from "lucide-react";
import { api } from "../api";
import { useAuth } from "../auth";
import { actorLabel, timeAgo } from "../format";
import type { AuditEntry } from "../types";
import { Pill, type Level } from "./ui";

type Note = AuditEntry & { link: string };
const seenKey = (uid?: number) => `wms-notes-seen-${uid ?? 0}`;

/** Bell with exceptions (short picks, big count differences, outages, requests). Unread = newer
 * than the last time this browser opened the panel. */
export function NotificationBell() {
  const { user } = useAuth();
  const nav = useNavigate();
  const [open, setOpen] = useState(false);
  const [seen, setSeen] = useState<number>(() => { try { return Number(localStorage.getItem(seenKey(user?.id))) || 0; } catch { return 0; } });
  const { data } = useQuery({ queryKey: ["notifications"], queryFn: () => api<{ items: Note[] }>("/api/notifications"), refetchInterval: 60_000 });
  const items = data?.items ?? [];
  const unread = items.filter((n) => n.id > seen).length;
  useEffect(() => {
    if (!open || !items.length) return;
    const top = items[0].id;
    setSeen(top);
    try { localStorage.setItem(seenKey(user?.id), String(top)); } catch { /* per-visit only */ }
  }, [open, items, user?.id]);
  const lvl = (l: string): Level => (l === "critical" ? "critical" : l === "warning" ? "warning" : "info");
  return (
    <div className="bell" style={{ position: "relative" }}>
      <button className="btn ghost icon" aria-label={`Notifications${unread ? `, ${unread} new` : ""}`} aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <Bell />{unread > 0 && <span className="bell-dot num">{unread > 9 ? "9+" : unread}</span>}
      </button>
      {open && (
        <>
          <div className="scrim clear" onClick={() => setOpen(false)} />
          <div className="note-panel" role="dialog" aria-label="Notifications">
            <div className="note-head"><b>Notifications</b><button className="btn sm ghost" onClick={() => { setOpen(false); nav("/activity?kind=exceptions"); }}>All exceptions</button></div>
            {items.length ? (
              <ul>{items.map((n) => (
                <li key={n.id} className={n.id > seen ? "new" : ""}>
                  <button onClick={() => { setOpen(false); nav(n.link); }}>
                    <Pill level={lvl(n.level)}>{n.level === "critical" ? "Critical" : n.level === "warning" ? "Warning" : "To do"}</Pill>
                    <span className="msg">{n.summary}</span>
                    <span className="meta">{timeAgo(n.created_at)} · {actorLabel(n.actor)}</span>
                  </button>
                </li>
              ))}</ul>
            ) : <p className="muted" style={{ padding: 16, margin: 0 }}>Nothing needs attention.</p>}
          </div>
        </>
      )}
    </div>
  );
}
