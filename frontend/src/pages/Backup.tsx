import { useQuery, useQueryClient } from "@tanstack/react-query";
import { DatabaseBackup, Download, FileSpreadsheet, FolderArchive, ShieldCheck, TriangleAlert } from "lucide-react";
import { api } from "../api";
import { ErrorBox, PageHead, Spinner } from "../components/ui";
import { actorLabel, fmtDateTime, fmtInt, timeAgo } from "../format";

interface Dataset { name: string; label: string; rows: number; allowed: boolean; main: boolean }
interface BackupInfo {
  datasets: Dataset[]; total_rows: number; can_backup: boolean; left_out: string[];
  last_backup: { at: string; by: string; format: string | null; days_ago: number } | null;
}

/** Download everything (admins) or one table at a time (managers). */
export function BackupPage() {
  const qc = useQueryClient();
  const { data, error } = useQuery({ queryKey: ["backup"], queryFn: () => api<BackupInfo>("/api/backup") });
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Spinner />;
  const last = data.last_backup;
  const stale = !last || last.days_ago >= 7;
  // the download is a plain link (the browser saves the file); refresh "last backup" shortly after
  const after = () => setTimeout(() => qc.invalidateQueries({ queryKey: ["backup"] }), 2500);
  const main = data.datasets.filter((d) => d.main), more = data.datasets.filter((d) => !d.main);
  const Rows = ({ items }: { items: Dataset[] }) => (
    <div className="table-wrap flat"><table className="compact">
      <thead><tr><th>Data</th><th className="r">Rows</th><th /></tr></thead>
      <tbody>{items.map((d) => (
        <tr key={d.name}><td><b>{d.label}</b> <span className="mono muted">{d.name}</span></td>
          <td className="r num">{fmtInt(d.rows)}</td>
          <td className="r">{d.allowed
            ? <a className="btn sm" href={`/api/export/${d.name}`}><Download />CSV</a>
            : <span className="muted" title="Only admins can export people">Admins only</span>}</td></tr>
      ))}</tbody></table></div>
  );
  return (
    <>
      <PageHead title="Backup & export" subtitle="Keep your own copy of the warehouse data, or take one table into a spreadsheet." />

      <div className="card">
        <div className="card-head"><h2>Full backup</h2><span className="hint">{fmtInt(data.total_rows)} rows across {data.datasets.length} tables</span></div>
        <p className={stale ? "notice warning" : "notice good"} style={{ display: "flex", gap: 8, alignItems: "center" }}>
          {stale ? <TriangleAlert size={16} /> : <ShieldCheck size={16} />}
          {last ? <span>Last backup <b title={fmtDateTime(last.at)}>{timeAgo(last.at)}</b> by {actorLabel(last.by)}
            {last.format && ` (${last.format.toUpperCase()})`}.{stale && " It's been a week or more: download a fresh one."}</span>
            : <span>No backup has been downloaded yet.</span>}
        </p>
        {data.can_backup ? (
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <a className="btn primary" href="/api/backup/download?format=zip" onClick={after}><FolderArchive />Download ZIP (CSV files)</a>
            <a className="btn" href="/api/backup/download?format=xlsx" onClick={after}><FileSpreadsheet />Download Excel workbook</a>
          </div>
        ) : <p className="muted">Only admins can download a full backup. You can export single tables below.</p>}
        <p className="muted" style={{ marginBottom: 0 }}>
          <DatabaseBackup size={14} style={{ verticalAlign: -2 }} /> The ZIP has one CSV per table plus a manifest (when, which app version, row counts);
          the workbook has one sheet per table. Left out on purpose: {data.left_out.join(" and ").toLowerCase()}.
          Store the file somewhere safe, such as your own cloud drive.
        </p>
      </div>

      <div className="card">
        <div className="card-head"><h2>Export one table</h2><span className="hint">CSV, opens in Excel, Numbers or Google Sheets</span></div>
        <Rows items={main} />
        {more.length > 0 && <details style={{ marginTop: 12 }}><summary className="muted">More tables ({more.length}): robots, forecasts, camera readings…</summary><Rows items={more} /></details>}
      </div>
    </>
  );
}
