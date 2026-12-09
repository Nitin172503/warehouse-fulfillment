import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { useAuth } from "./auth";
import { Layout } from "./components/Layout";
import { Spinner } from "./components/ui";
import { AccountPage } from "./pages/Account";
import { ActivityPage } from "./pages/Activity";
import { DashboardPage } from "./pages/Dashboard";
import { ForecastingPage } from "./pages/Forecasting";
import { CountsPage } from "./pages/Counts";
import { CustomersPage } from "./pages/Customers";
import { PackingSlipPage } from "./pages/PackingSlip";
import { InventoryPage } from "./pages/Inventory";
import { AdminLoginPage, ForgotPage, LoginPage, SetPasswordPage, SignupPage } from "./pages/Login";
import { OrdersPage } from "./pages/Orders";
import { ProductsPage } from "./pages/Products";
import { ProductDetailPage } from "./pages/ProductDetail";
import { PurchasingPage } from "./pages/Purchasing";
import { ReceivingPage } from "./pages/Receiving";
import { ReturnsPage } from "./pages/Returns";
import { LabelsPage } from "./pages/Labels";
import { ReportsPage } from "./pages/Reports";
import { ShrinkPage } from "./pages/Shrink";
import { BackupPage } from "./pages/Backup";
import { IntegrationsPage } from "./pages/Integrations";
import { ScanPage } from "./pages/Scan";
import { SettingsPage } from "./pages/Settings";
import { UsersPage } from "./pages/Users";
import { WarehouseMapPage } from "./pages/WarehouseMap";
import { WarehousesPage } from "./pages/Warehouses";

export function App() {
  const { user, loading, can } = useAuth();
  const loc = useLocation();
  if (loading) return <Spinner label="Starting…" />;
  if (!user) {
    return (
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/admin/login" element={<AdminLoginPage />} />
        <Route path="/signup" element={<SignupPage />} />
        <Route path="/forgot" element={<ForgotPage />} />
        <Route path="/invite/:token" element={<SetPasswordPage />} />
        <Route path="/reset/:token" element={<SetPasswordPage />} />
        <Route path="/admin/*" element={<Navigate to={`/admin/login?next=${encodeURIComponent(loc.pathname === "/admin" ? "/users" : loc.pathname)}`} replace />} />
        <Route path="*" element={<Navigate to={`/login?next=${encodeURIComponent(loc.pathname + loc.search)}`} replace />} />
      </Routes>
    );
  }
  return (
    <Routes>
      <Route path="/login" element={<Navigate to="/" replace />} />
      <Route path="/admin/login" element={<Navigate to={can("admin") ? "/users" : "/"} replace />} />
      <Route path="/admin" element={<Navigate to={can("admin") ? "/users" : "/"} replace />} />
      <Route path="/signup" element={<Navigate to="/" replace />} />
      <Route path="/forgot" element={<Navigate to="/account" replace />} />
      <Route path="/invite/:token" element={<SetPasswordPage />} />
      <Route path="/reset/:token" element={<SetPasswordPage />} />
      <Route element={<Layout />}>
        <Route index element={<DashboardPage />} />
        <Route path="orders" element={<OrdersPage />} />
        <Route path="orders/:id/slip" element={<PackingSlipPage />} />
        <Route path="customers" element={<CustomersPage />} />
        <Route path="inventory" element={<InventoryPage />} />
        <Route path="inventory/:id" element={<ProductDetailPage />} />
        <Route path="counts" element={<CountsPage />} />
        <Route path="scan" element={<ScanPage />} />
        <Route path="labels" element={<LabelsPage />} />
        <Route path="warehouses" element={<WarehousesPage />} />
        <Route path="warehouses/:id" element={<WarehouseMapPage />} />
        <Route path="purchasing" element={<PurchasingPage />} />
        <Route path="receiving" element={<ReceivingPage />} />
        <Route path="returns" element={<ReturnsPage />} />
        <Route path="forecasting" element={<ForecastingPage />} />
        <Route path="products" element={<ProductsPage />} />
        <Route path="activity" element={<ActivityPage />} />
        <Route path="reports" element={<ReportsPage />} />
        <Route path="shrink" element={<ShrinkPage />} />
        <Route path="backup" element={<BackupPage />} />
        {can("manager") && <Route path="integrations" element={<IntegrationsPage />} />}
        <Route path="account" element={<AccountPage />} />
        {can("admin") && <Route path="users" element={<UsersPage />} />}
        {can("admin") && <Route path="settings" element={<SettingsPage />} />}
        <Route path="*" element={<div className="center"><div><h2>Page not found</h2><Link to="/">Back to the dashboard</Link></div></div>} />
      </Route>
    </Routes>
  );
}
