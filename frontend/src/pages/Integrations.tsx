import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, Camera, Database, ExternalLink, FlaskConical, LineChart, Mail, Route, ScanLine, Truck } from "lucide-react";
import type { ReactNode } from "react";
import { api, patch } from "../api";
import { useAuth } from "../auth";
import { useToast } from "../components/Toasts";
import { ErrorBox, PageHead, Pill, Spinner, type Level } from "../components/ui";
import { timeAgo } from "../format";

type Status = "on" | "off" | "attention" | "waiting" | "not_set_up";
interface Integration {
  key: string; name: string; what: string; status: Status; link: string; external: boolean;
  stats: { label: string; value: string | number }[]; note: string | null; last_run: string | null;
  toggle: { setting: string; value: boolean } | null;
}
interface IntegrationsOut { items: Integration[]; worker_note: string | null; checked_at: string }

const ICONS: Record<string, ReactNode> = {
  robots: <Bot />, cameras: <Camera />, forecasting: <LineChart />, routing: <Route />, replenishment: <Truck />,
  scanner: <ScanLine />, email: <Mail />, database: <Database />, simulator: <FlaskConical />,
};
const STATUS: Record<Status, [Level, string]> = {
  on: ["good", "Working"], off: ["neutral", "Off"], attention: ["warning", "Needs a look"],
  waiting: ["info", "Starting"], not_set_up: ["neutral", "Not set up"],
};
const OPEN_LABEL: Record<string, string> = {
  robots: "Open robots", cameras: "Open stock counts", forecasting: "Open forecasting", routing: "Open orders",
  replenishment: "Open purchase orders", scanner: "Open scanner", email: "Open settings", database: "Open reports",
  simulator: "Open simulator",
};

/** Every built-in integration on one page: robots, cameras, forecasting, agents, scanner, email,
 *  database and the separate simulator. Live status, a few numbers, and where to use each one. */
export function IntegrationsPage() {
  const { data, error } = useQuery({ queryKey: ["integrations"], queryFn: () => api<IntegrationsOut>("/api/integrations"),
    refetchInterval: 15_000 });
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Spinner />;
  const working = data.items.filter((i) => i.status === "on").length;
  const attention = data.items.filter((i) => i.status === "attention");
  return (
    <div className="page">
      <PageHead title="Integrations"
        subtitle={`${working} of ${data.items.length} working${attention.length ? ` · ${attention.length} need a look` : ""} · checked ${timeAgo(data.checked_at)}`} />
      {data.worker_note && <div className="card" style={{ marginBottom: 14 }}>{data.worker_note}</div>}
      <div className="integrations">
        {data.items.map((i) => <IntegrationCard key={i.key} item={i} />)}
      </div>
    </div>
  );
}

function IntegrationCard({ item: i }: { item: Integration }) {
  const { can } = useAuth();
  const qc = useQueryClient();
  const toast = useToast();
  const flip = useMutation({
    mutationFn: (on: boolean) => patch("/api/settings/inventory", { [i.toggle!.setting]: on }),
    onSuccess: (_r, on) => {
      for (const k of ["integrations", "inventory-settings", "counts", "home"]) qc.invalidateQueries({ queryKey: [k] });
      toast("good", `${i.name} turned ${on ? "on" : "off"}`);
    },
    onError: (e: Error) => toast("critical", `Couldn't change ${i.name.toLowerCase()}`, e.message),
  });
  const [level, label] = STATUS[i.status];
  const open = i.external
    ? <a className="btn sm" href={i.link} target="_blank" rel="noreferrer">{OPEN_LABEL[i.key]}<ExternalLink /></a>
    : <Link className="btn sm" to={i.link}>{OPEN_LABEL[i.key] ?? "Open"}</Link>;
  return (
    <section className={`card integration ${i.status}`}>
      <header>
        <span className="integration-icon">{ICONS[i.key]}</span>
        <h3>{i.name}</h3>
        <Pill level={level}>{label}</Pill>
      </header>
      <p className="integration-what">{i.what}</p>
      <dl className="integration-stats">
        {i.stats.map((s) => <div key={s.label}><dt>{s.label}</dt><dd>{s.value}</dd></div>)}
      </dl>
      {i.note && <p className="integration-note">{i.note}</p>}
      <footer>
        {open}
        {i.toggle && can("admin") && (
          <label className="chk">
            <input type="checkbox" checked={i.toggle.value} disabled={flip.isPending} onChange={(e) => flip.mutate(e.target.checked)} />
            On
          </label>
        )}
        {i.last_run && <span className="integration-run">Ran {timeAgo(i.last_run)}</span>}
      </footer>
    </section>
  );
}
