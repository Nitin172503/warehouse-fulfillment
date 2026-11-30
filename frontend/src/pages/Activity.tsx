import { useState } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { api } from "../api";
import { PageHead, Pill, Segmented } from "../components/ui";
import { actorLabel, fmtDateTime, timeAgo } from "../format";
import type { AuditEntry } from "../types";

const PAGE = 100;

export function ActivityPage() {
  const [kind, setKind] = useState("");
  const [q, setQ] = useState("");
  const query = useInfiniteQuery({
    queryKey: ["activity", "log", kind, q],
    initialPageParam: 0,
    queryFn: ({ pageParam }) => api<AuditEntry[]>(`/api/activity?limit=${PAGE}${kind ? `&kind=${kind}` : ""}${q ? `&q=${encodeURIComponent(q)}` : ""}${pageParam ? `&before_id=${pageParam}` : ""}`),
    getNextPageParam: (last) => (last.length === PAGE ? last[last.length - 1].id : undefined),
  });
  const items = query.data?.pages.flat() ?? [];
  return (
    <>
      <PageHead title="Activity log" subtitle="Every decision and change, by people and by agents, with the reason. Nothing is ever deleted." />
      <div className="toolbar">
        <Segmented label="Who" value={kind} onChange={setKind} options={[{ value: "", label: "Everything" }, { value: "agents", label: "Agents, robots & cameras" },
          { value: "people", label: "People" }, { value: "exceptions", label: "Exceptions" }]} />
        <span className="grow" />
        <label className="search"><Search /><input className="input" placeholder="Search, e.g. ORD-000012 or SKU-003" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search activity" /></label>
      </div>
      <div className="card">
        <ul className="feed">
          {items.map((a) => (
            <li key={a.id}><span className="t" title={fmtDateTime(a.created_at)}>{timeAgo(a.created_at)}</span>
              <div>{a.level !== "info" && <><Pill level={a.level === "critical" ? "critical" : "warning"}>{a.level === "critical" ? "Critical" : "Warning"}</Pill>{" "}</>}
                {a.summary}
                <div className="why">{actorLabel(a.actor)}{typeof a.detail?.reason === "string" && a.detail.reason !== "new order" ? ` · ${a.detail.reason}` : ""}</div></div></li>
          ))}
          {!items.length && <li><span /><span className="muted">{query.isLoading ? "Loading…" : "Nothing matches."}</span></li>}
        </ul>
        {query.hasNextPage && <button className="btn" style={{ marginTop: 12 }} disabled={query.isFetchingNextPage} onClick={() => query.fetchNextPage()}>Load older</button>}
      </div>
    </>
  );
}
