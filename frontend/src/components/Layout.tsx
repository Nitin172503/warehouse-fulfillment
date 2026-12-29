import { Suspense, useEffect, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { Spinner } from "./ui";
import { ErrorBoundary } from "./ErrorBoundary";
import { useInstall } from "../pwa";
import { useQuery } from "@tanstack/react-query";
import { Activity, AppWindow, BarChart3, CalendarClock, DatabaseBackup, Barcode as BarcodeIcon, Boxes, Contact, ClipboardCheck, ClipboardList, Factory, HelpCircle, Info, LayoutDashboard, LineChart, LogOut, Menu, Plug, Monitor, Moon, Package, PackageOpen, ScanLine, Undo2, Search, Settings, ShoppingCart, Sun, TrendingDown, UserCog, Users, Warehouse } from "lucide-react";
import { api } from "../api";
import { useAuth } from "../auth";
import { useLiveUpdates } from "../realtime";
import { useRoleLabels } from "../roles";
import { CommandPalette } from "./CommandPalette";
import { NotificationBell } from "./Notifications";
import { useTheme, type ThemeChoice } from "../theme";
import type { AuthConfig, Dashboard } from "../types";

function ThemeSwitch() {
  const [choice, setChoice] = useTheme();
  const opts: [ThemeChoice, React.ReactNode, string][] = [["light", <Sun key="l" />, "Light"], ["system", <Monitor key="s" />, "Match system"], ["dark", <Moon key="d" />, "Dark"]];
  return (
    <div className="theme-switch" role="group" aria-label="Colour theme">
      {opts.map(([v, icon, label]) => <button key={v} type="button" aria-pressed={choice === v} title={label} aria-label={label} onClick={() => setChoice(v)}>{icon}</button>)}
    </div>
  );
}

function DemoBadge() {
  const [open, setOpen] = useState(false);
  return (
    <span className="demo-badge">
      <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)} onBlur={() => setTimeout(() => setOpen(false), 150)}><Info size={12} />Demo</button>
      {open && <span className="popover" role="note">Demo mode: orders arrive automatically, robots and cameras are simulated, and an autopilot ships orders and approves and receives purchase orders after a few minutes.</span>}
    </span>
  );
}

/** Tells guests what they're seeing and how to get further. */
function GuestBar() {
  const { logout } = useAuth();
  const nav = useNavigate();
  const { data: cfg } = useQuery({ queryKey: ["auth-config"], queryFn: () => api<AuthConfig>("/api/auth/config"), staleTime: 60_000 });
  const leave = async (to: string) => { await logout(); nav(to, { replace: true }); };
  return (
    <div className="guest-bar no-print" role="note">
      <span><b>You're looking around as a guest.</b> Nothing can be changed, and the names and details of customers, staff and suppliers are hidden.</span>
      <div>
        {cfg?.allow_signup && <button className="btn sm" onClick={() => leave("/signup")}>Request an account</button>}
        <button className="btn sm primary" onClick={() => leave("/login")}>Sign in</button>
      </div>
    </div>
  );
}

export function Layout() {
  const { user, logout, can } = useAuth();
  const live = useLiveUpdates(!!user);
  const [palette, setPalette] = useState(false);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const typing = /input|textarea|select/i.test((e.target as HTMLElement)?.tagName ?? "");
      if ((e.key === "k" && (e.metaKey || e.ctrlKey)) || (e.key === "/" && !typing)) { e.preventDefault(); setPalette(true); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  const { roleName } = useRoleLabels();
  const [open, setOpen] = useState(false);
  const loc = useLocation();
  useEffect(() => setOpen(false), [loc.pathname]);
  const { data: dash } = useQuery({ queryKey: ["dashboard"], queryFn: () => api<Dashboard>("/api/dashboard"), refetchInterval: 30_000 });
  const { data: cfg } = useQuery({ queryKey: ["auth-config"], queryFn: () => api<{ demo: boolean }>("/api/auth/config"), staleTime: Infinity });

  const link = (to: string, icon: React.ReactNode, label: string, count?: number) => (
    <NavLink to={to} end={to === "/"}>{icon}<span>{label}</span>{!!count && <span className="count num">{count}</span>}</NavLink>
  );

  return (
    <div className="app">
      <aside className={`side${open ? " open" : ""}`} aria-label="Main navigation">
        <div className="brand"><div className="logo"><Warehouse size={18} /></div><div>Warehouse Control<small>Inventory & fulfillment {cfg?.demo && <DemoBadge />}</small></div></div>
        <div className="side-tools">
          <button className="search-btn" onClick={() => setPalette(true)} aria-label="Search (Command K)"><Search /><span>Search</span><kbd>⌘K</kbd></button>
          {!user?.guest && <NotificationBell />}
        </div>
        <nav className="nav">
          {link("/", <LayoutDashboard />, "Dashboard")}
          <div className="nav-group">Operations</div>
          {link("/orders", <ShoppingCart />, "Orders", dash?.kpis.backordered)}
          {!user?.guest && link("/customers", <Contact />, "Customers")}
          {link("/inventory", <Boxes />, "Inventory", dash?.kpis.low_stock)}
          {link("/receiving", <PackageOpen />, "Receiving")}
          {link("/returns", <Undo2 />, "Returns")}
          {link("/counts", <ClipboardCheck />, "Stock counts", dash?.kpis.counts_open)}
          {link("/expiry", <CalendarClock />, "Expiry dates")}
          {can("operator") && link("/scan", <ScanLine />, "Scanner")}
          {link("/labels", <BarcodeIcon />, "Labels")}
          {link("/warehouses", <Factory />, "Warehouses & robots")}
          <div className="nav-group">Planning</div>
          {link("/purchasing", <ClipboardList />, "Purchase orders", dash?.kpis.drafts)}
          {link("/forecasting", <LineChart />, "Forecasting")}
          {link("/products", <Package />, "Products")}
          <div className="nav-group">Oversight</div>
          {link("/reports", <BarChart3 />, "Reports")}
          {link("/shrink", <TrendingDown />, "Shrink")}
          {can("manager") && link("/backup", <DatabaseBackup />, "Backup & export")}
          {can("manager") && link("/integrations", <Plug />, "Integrations")}
          {link("/activity", <Activity />, "Activity log")}
          {can("admin") && link("/users", <Users />, "Users", dash?.kpis.people_waiting)}
          {can("admin") && link("/settings", <Settings />, "Settings")}
          {link("/help", <HelpCircle />, "Help")}
        </nav>
        <div className="side-foot">
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
            <span className={`live${live ? " on" : ""}`} title={live ? "Receiving live updates" : "Reconnecting…"}><i />{live ? "Live" : "Reconnecting…"}</span>
            <ThemeSwitch />
          </div>
          <InstallButton />
          <div className="userbox">
            <div className="avatar" aria-hidden>{user?.name.slice(0, 1).toUpperCase()}</div>
            <div className="who"><b>{user?.name}</b><span>{user?.guest ? "View only" : roleName(user?.role)}</span></div>
            {!user?.guest && <NavLink to="/account" className="btn ghost icon" style={{ marginLeft: "auto" }} title="Account" aria-label="Account settings"><UserCog /></NavLink>}
            <button className="btn ghost icon" style={user?.guest ? { marginLeft: "auto" } : undefined} onClick={logout} title={user?.guest ? "Leave guest view" : "Sign out"} aria-label={user?.guest ? "Leave guest view" : "Sign out"}><LogOut /></button>
          </div>
        </div>
      </aside>
      {open && <div className="scrim" onClick={() => setOpen(false)} style={{ zIndex: 25 }} />}
      <div>
        <div className="topbar">
          <button className="btn ghost icon" onClick={() => setOpen(true)} aria-label="Open menu"><Menu /></button>
          <b>Warehouse Control</b>
          <span style={{ marginLeft: "auto", display: "flex", alignItems: "center", gap: 4 }}>
            <button className="btn ghost icon" onClick={() => setPalette(true)} aria-label="Search"><Search /></button>
            {!user?.guest && <NotificationBell />}
          </span>
        </div>
        <main className="main">
          {user?.guest && <GuestBar />}
          <ErrorBoundary key={loc.pathname}><Suspense fallback={<Spinner />}><Outlet /></Suspense></ErrorBoundary>
          <CommandPalette open={palette} onClose={() => setPalette(false)} />
          <nav className="bottom-nav" aria-label="Quick navigation">
            <NavLink to="/" end><LayoutDashboard /><span>Home</span></NavLink>
            {can("operator") && <NavLink to="/scan"><ScanLine /><span>Scan</span></NavLink>}
            <NavLink to="/counts"><ClipboardCheck /><span>Counts</span>{!!dash?.kpis.counts_open && <i className="num">{dash.kpis.counts_open}</i>}</NavLink>
            <NavLink to="/orders"><ShoppingCart /><span>Orders</span></NavLink>
            <button onClick={() => setOpen(true)}><Menu /><span>More</span></button>
          </nav>
        </main>
      </div>
    </div>
  );
}

/** Shown only when the browser offers to install the app (Chrome, Edge, Android). */
function InstallButton() {
  const { canInstall, installed, install } = useInstall();
  if (!canInstall || installed) return null;
  return <button className="btn sm" style={{ width: "100%", justifyContent: "center", marginBottom: 8 }} onClick={() => install()}>
    <AppWindow />Install app</button>;
}
