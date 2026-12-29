import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { lazyPage } from "./lazyPage";
import { useAuth } from "./auth";
import { Layout } from "./components/Layout";
import { Spinner } from "./components/ui";
import { DashboardPage } from "./pages/Dashboard";
import { AdminLoginPage, ForgotPage, LoginPage, SetPasswordPage, SignupPage } from "./pages/Login";

// Pages load on first visit, so the first download stays small (dashboard and sign-in are built in).
const AccountPage = lazyPage(() => import("./pages/Account"), "AccountPage");
const ActivityPage = lazyPage(() => import("./pages/Activity"), "ActivityPage");
const ForecastingPage = lazyPage(() => import("./pages/Forecasting"), "ForecastingPage");
const CountsPage = lazyPage(() => import("./pages/Counts"), "CountsPage");
const CustomersPage = lazyPage(() => import("./pages/Customers"), "CustomersPage");
const PackingSlipPage = lazyPage(() => import("./pages/PackingSlip"), "PackingSlipPage");
const InventoryPage = lazyPage(() => import("./pages/Inventory"), "InventoryPage");
const OrdersPage = lazyPage(() => import("./pages/Orders"), "OrdersPage");
const ProductsPage = lazyPage(() => import("./pages/Products"), "ProductsPage");
const ProductDetailPage = lazyPage(() => import("./pages/ProductDetail"), "ProductDetailPage");
const PurchasingPage = lazyPage(() => import("./pages/Purchasing"), "PurchasingPage");
const ReceivingPage = lazyPage(() => import("./pages/Receiving"), "ReceivingPage");
const ReturnsPage = lazyPage(() => import("./pages/Returns"), "ReturnsPage");
const LabelsPage = lazyPage(() => import("./pages/Labels"), "LabelsPage");
const ReportsPage = lazyPage(() => import("./pages/Reports"), "ReportsPage");
const ShrinkPage = lazyPage(() => import("./pages/Shrink"), "ShrinkPage");
const HelpPage = lazyPage(() => import("./pages/Help"), "HelpPage");
const ExpiryPage = lazyPage(() => import("./pages/Expiry"), "ExpiryPage");
const BackupPage = lazyPage(() => import("./pages/Backup"), "BackupPage");
const IntegrationsPage = lazyPage(() => import("./pages/Integrations"), "IntegrationsPage");
const ScanPage = lazyPage(() => import("./pages/Scan"), "ScanPage");
const SettingsPage = lazyPage(() => import("./pages/Settings"), "SettingsPage");
const UsersPage = lazyPage(() => import("./pages/Users"), "UsersPage");
const WarehouseMapPage = lazyPage(() => import("./pages/WarehouseMap"), "WarehouseMapPage");
const WarehousesPage = lazyPage(() => import("./pages/Warehouses"), "WarehousesPage");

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
        {!user.guest && <Route path="customers" element={<CustomersPage />} />}
        <Route path="inventory" element={<InventoryPage />} />
        <Route path="inventory/:id" element={<ProductDetailPage />} />
        <Route path="counts" element={<CountsPage />} />
        <Route path="expiry" element={<ExpiryPage />} />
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
        {!user.guest && <Route path="account" element={<AccountPage />} />}
        <Route path="help" element={<HelpPage />} />
        {can("admin") && <Route path="users" element={<UsersPage />} />}
        {can("admin") && <Route path="settings" element={<SettingsPage />} />}
        <Route path="*" element={<div className="center"><div><h2>Page not found</h2><Link to="/">Back to the dashboard</Link></div></div>} />
      </Route>
    </Routes>
  );
}
