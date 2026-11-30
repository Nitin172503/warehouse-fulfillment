import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Activity, Boxes, ClipboardCheck, ClipboardList, Factory, Info, LayoutDashboard, LineChart, LogOut, Menu, Package, Settings, ShoppingCart, UserCog, Users, Warehouse } from "lucide-react";
import { api } from "../api";
import { useAuth } from "../auth";
import { useLiveUpdates } from "../realtime";
import { useRoleLabels } from "../roles";
import type { Dashboard } from "../types";

export function Layout() {
  const { user, logout, can } = useAuth();
  const live = useLiveUpdates(!!user);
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
        <div className="brand"><div className="logo"><Warehouse size={18} /></div><div>Warehouse Control<small>Inventory & fulfillment</small></div></div>
        <nav className="nav">
          {link("/", <LayoutDashboard />, "Dashboard")}
          <div className="nav-group">Operations</div>
          {link("/orders", <ShoppingCart />, "Orders", dash?.kpis.backordered)}
          {link("/inventory", <Boxes />, "Inventory", dash?.kpis.low_stock)}
          {link("/counts", <ClipboardCheck />, "Stock counts", dash?.kpis.counts_open)}
          {link("/warehouses", <Factory />, "Warehouses & robots")}
          <div className="nav-group">Planning</div>
          {link("/purchasing", <ClipboardList />, "Purchase orders", dash?.kpis.drafts)}
          {link("/forecasting", <LineChart />, "Forecasting")}
          {link("/products", <Package />, "Products")}
          <div className="nav-group">Oversight</div>
          {link("/activity", <Activity />, "Activity log")}
          {can("admin") && link("/users", <Users />, "Users", dash?.kpis.people_waiting)}
          {can("admin") && link("/settings", <Settings />, "Settings")}
        </nav>
        <div className="side-foot">
          <span className={`live${live ? " on" : ""}`} title={live ? "Receiving live updates" : "Reconnecting…"}><i />{live ? "Live" : "Reconnecting…"}</span>
          <div className="userbox">
            <div className="avatar" aria-hidden>{user?.name.slice(0, 1).toUpperCase()}</div>
            <div className="who"><b>{user?.name}</b><span>{roleName(user?.role)}</span></div>
            <NavLink to="/account" className="btn ghost icon" style={{ marginLeft: "auto" }} title="Account" aria-label="Account settings"><UserCog /></NavLink>
            <button className="btn ghost icon" onClick={logout} title="Sign out" aria-label="Sign out"><LogOut /></button>
          </div>
        </div>
      </aside>
      {open && <div className="scrim" onClick={() => setOpen(false)} style={{ zIndex: 25 }} />}
      <div>
        <div className="topbar">
          <button className="btn ghost icon" onClick={() => setOpen(true)} aria-label="Open menu"><Menu /></button>
          <b>Warehouse Control</b>
          <span className={`live${live ? " on" : ""}`} style={{ marginLeft: "auto" }}><i />{live ? "Live" : ""}</span>
        </div>
        <main className="main">
          {cfg?.demo && (
            <div className="demo-banner"><Info />
              <span>Demo mode: orders arrive automatically, robots and cameras are simulated, and an autopilot approves and receives purchase orders after a few minutes.</span>
            </div>
          )}
          <Outlet />
        </main>
      </div>
    </div>
  );
}
