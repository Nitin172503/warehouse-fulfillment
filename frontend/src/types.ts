export type Role = "viewer" | "operator" | "manager" | "admin";

export interface User {
  /** Looking around without an account: view only, personal details removed by the server. */
  guest: boolean;
  id: number;
  email: string;
  name: string;
  role: Role;
  is_active: boolean;
  status: "active" | "invited" | "pending" | "deactivated";
  reset_requested_at: string | null;
  created_at: string;
  last_login_at: string | null;
}

export interface HomeTask {
  count: number; title: string; detail: string; link: string; kind: string; level: "critical" | "warning" | "info";
  preview: { label: string; sub: string; link: string }[]; oldest_at: string | null;
  progress: { done: number; total: number; label: string } | null;
  action: { label: string; link?: string; post?: string; confirm?: string } | null;
}
export interface SetupItem { key: string; title: string; detail: string; link: string | null; done: boolean; optional?: boolean }
export interface Home { role: Role; tasks: HomeTask[]; setup: { items: SetupItem[]; done: number; total: number } | null }
export interface SearchHit { id: number; label: string; sub: string; link: string }
export interface SearchResults { orders: SearchHit[]; products: SearchHit[]; bins: SearchHit[]; people: SearchHit[] }

export interface AuthConfig { demo: boolean; allow_signup: boolean; allow_guest: boolean; role_labels: Record<Role, string>; demo_accounts: { email: string; name: string; role: Role }[]; demo_password: string | null }
export interface OneTimeLink { url: string; expires_at: string; kind: "invite" | "reset"; emailed?: boolean }

export type OrderStatus = "allocated" | "picking" | "backordered" | "picked" | "shipped" | "cancelled";

export interface Customer {
  id: number; name: string; email: string | null; phone: string | null; address: string | null; city: string | null;
  postcode: string | null; country: string | null; x: number; y: number; notes: string | null; created_at: string;
  orders?: number; last_order_at?: string | null; units?: number;
}

export interface OrderSummary {
  id: number;
  number: string;
  customer: string;
  customer_id?: number | null;
  status: OrderStatus;
  source: string;
  destination: { x: number; y: number } | null; // null for guests
  created_at: string;
  picked_at: string | null;
  shipped_at: string | null;
  reroute_count: number;
  units: number;
  items: { product_id: number; name: string | null; qty: number }[];
  warehouses: number[];
}

export interface AuditEntry {
  id: number;
  created_at: string;
  actor: string;
  action: string;
  entity: string;
  entity_id: string | null;
  summary: string;
  level: "info" | "warning" | "critical";
  detail: Record<string, unknown> | null;
}

export interface OrderDetail extends OrderSummary {
  lines: { product_id: number; sku: string; name: string; qty: number; unallocated: number }[];
  allocations: {
    id: number; warehouse_id: number; warehouse: string; location: string; product_id: number; sku: string;
    name: string; qty: number; picked_qty: number; status: "reserved" | "picked" | "short" | "cancelled"; job_id: number;
  }[];
  jobs: { id: number; warehouse: string; status: string; robot_id: number | null; started_at: string | null; finished_at: string | null }[];
  history: AuditEntry[];
}

export interface Product {
  id: number; sku: string; name: string; unit_cost: number; lead_time_days: number; service_level: number; is_active: boolean; track_expiry: boolean; on_hand?: number;
}

export interface InventoryRow extends Product {
  warehouses: Record<string, { warehouse_id: number; online: boolean; on_hand: number; available: number; on_order: number }>;
  available: number; on_hand: number; reserved: number; on_order: number; stock_value: number; forecast_7d: number;
  days_of_cover: number | null; status: "ok" | "low" | "out";
}

export interface Bin {
  stock_id: number; warehouse_id: number; warehouse: string; online: boolean; location_id: number; location: string;
  product_id: number; sku: string; name: string; on_hand: number; reserved: number; available: number;
  capacity: number | null; bin_load: number; last_counted_at: string | null;
}

export interface Movement {
  id: number; created_at: string; warehouse: string; location: string; product_id: number; sku: string; name: string;
  delta: number; kind: string; reason: string | null; reference: string | null; note: string | null; actor: string;
  lot: string | null; expiry_date: string | null;
}

export interface LocationRow { id: number; code: string; capacity: number | null; load: number; contents: string[]; last_counted_at: string | null }

export type CountStatus = "open" | "awaiting_approval" | "done" | "rejected" | "skipped";
export interface StockCount {
  id: number; created_at: string; warehouse_id: number; warehouse: string; location_id: number; location: string;
  product_id: number; sku: string; name: string; source: "cycle" | "manual" | "import" | "recount" | "aisle"; status: CountStatus;
  priority_reason: string | null; due_date: string | null; recount_requested: boolean; counted: number | null;
  expected: number | null; variance: number | null; reason: string | null; note: string | null; value: number;
  counted_by: string | null; counted_at: string | null; decided_by: string | null; decided_at: string | null; decision_note: string | null;
  camera_disagrees?: boolean;
}

export interface Accuracy { counts: number; exact: number; pct: number | null; within_2pct: number | null }
export interface InventoryRules { approval_units: number; approval_value: number; daily_counts_per_site: number; stale_count_days: number; expiry_warning_days: number; auto_count: boolean }
export interface InventoryAlert { level: "critical" | "serious" | "warning" | "info"; kind: string; title: string; detail: string; link: string }
export interface InventoryAlerts { alerts: InventoryAlert[]; accuracy: Accuracy; settings: InventoryRules; reasons: { value: string; label: string }[] }

export interface ProductDetail {
  product: Product; on_hand: number; reserved: number; available: number; stock_value: number; forecast_7d: number;
  days_of_cover: number | null; lead_time_demand: number; safety_factor: number; bins: Bin[];
  history: { day: string; on_hand: number }[];
  open_orders: { order_id: number; number: string; customer: string; status: OrderStatus; warehouse: string; location: string; qty: number }[];
  open_pos: { id: number; number: string; status: string; warehouse: string; qty: number; source: string; created_at: string }[];
  counts: StockCount[]; movements: Movement[];
  reorder: { warehouse_id: number; warehouse: string; share: number; reorder_point: number; position: number; suggested_qty: number }[];
}

export interface Robot { id: number; code: string; status: string; battery: number; jobs_completed: number; distance: number }

export interface Warehouse {
  id: number; code: string; name: string; x: number; y: number; online: boolean; aisles: number; aisle_length: number;
  queued_jobs: number; units_on_hand: number; robots: Robot[];
}

export interface Floor {
  id: number; code: string; online: boolean; width: number; height: number; dock: [number, number];
  bins: { id: number; code: string; x: number; y: number; sku: string | null; name?: string; on_hand: number; reserved: number;
    capacity: number | null; picks_7d: number; last_counted_at: string | null }[];
  robots: { id: number; code: string; status: string; x: number; y: number; battery: number; order: string | null; route: number[][]; stops: number[][] }[];
}

export interface PurchaseOrder {
  id: number; number: string; warehouse_id: number; warehouse?: string; supplier: string;
  status: "draft" | "ordered" | "received" | "cancelled"; source: "manual" | "agent"; reason: string | null;
  expected_date: string | null; created_at: string; ordered_at: string | null; received_at: string | null;
  units: number; value: number;
  lines: { id: number; product_id: number; sku: string; name: string; qty: number; received_qty: number; damaged_qty: number; track_expiry: boolean }[];
}

export interface PutAway { sku: string; name: string; location: string; qty: number; lot: string | null; expiry: string | null }

export type LotStatus = "expired" | "soon" | "ok" | "no_date";
export interface Lot {
  id: number; lot_code: string; expiry_date: string | null; days_left: number | null; status: LotStatus; qty: number; value: number;
  product_id: number; sku: string; name: string; warehouse_id: number; warehouse: string; location: string; received_at: string;
}
export interface LotList {
  items: Lot[]; warning_days: number; tracked_products: number; units_without_lot: number;
  summary: Record<LotStatus, { lots: number; units: number; value: number }>;
}

export type ReturnReason = "damaged" | "wrong_item" | "not_needed" | "late" | "other";

export interface ReturnOrder {
  id: number; number: string; order_id: number; order: string | null; customer: string;
  warehouse_id: number; warehouse: string | null; status: "open" | "received" | "cancelled";
  reason: ReturnReason; note: string | null; created_at: string; received_at: string | null; units: number;
  lines: { id: number; product_id: number; sku: string; name: string; qty: number; restocked_qty: number; scrapped_qty: number }[];
}

export interface Returnable {
  order_id: number; order: string; customer: string; status: string; shipped_at: string | null;
  warehouse_id: number | null; warehouse: string | null;
  lines: { product_id: number; sku: string; name: string; shipped: number; returned: number; returnable: number }[];
}

export interface Dashboard {
  kpis: {
    orders_24h: number; shipped_24h: number; open_orders: number; ready_to_ship: number; backordered: number;
    avg_cycle_s: number | null; p95_cycle_s: number | null; robots_busy: number; robots_total: number;
    queued_jobs: number; stock_value: number; low_stock: number; drafts: number;
    inventory_accuracy: number | null; counts_30d: number; counts_open: number; people_waiting: number;
    median_cycle_s: number | null; orders_prev_24h: number; shipped_prev_24h: number;
  };
  orders_per_day: { day: string; received: number; shipped: number }[];
  series: { range: "24h" | "7d" | "14d" | "30d"; points: { t: string; received: number; shipped: number }[] };
  trends: { orders: number[]; shipped: number[] };
  attention: { level: "critical" | "serious" | "warning" | "info"; title: string; detail: string; link: string }[];
}
