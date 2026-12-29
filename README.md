# Warehouse Inventory & Fulfillment

### 🔗 Live website: [warehouse-wms-yh3k.onrender.com](https://warehouse-wms-yh3k.onrender.com)

Choose **Look around as a guest** on the sign-in page (view only, personal details hidden) or request an
account there. (No guest button? The administrator has switched it off.) The app runs on a free server, so
the first visit can take about a minute to load. The
[simulator](https://nitin172503.github.io/warehouse-fulfillment/) runs in your browser and needs no account.

A full-stack warehouse management system: **robots pick items**, **shelf cameras check stock**,
**ML forecasts demand**, and **agents route and reroute orders**. People sign in with roles and
work on real, persistent data in PostgreSQL. The front end updates live.

This repo has two apps that share one set of Python algorithms:

| | What it is | Stack | Where |
|---|---|---|---|
| **Warehouse Control** (`src/wms`, `frontend/`) | The real system: accounts, orders, stock ledger, purchase orders, robots, cameras, forecasts | FastAPI · PostgreSQL · SQLAlchemy/Alembic · React + TypeScript · WebSockets | [Live website](https://warehouse-wms-yh3k.onrender.com) (Render) |
| **Simulator** (`src/warehouse`) | A self-contained simulation of the same network, for exploring scenarios | Python engine; runs in the browser via Pyodide | [GitHub Pages](https://nitin172503.github.io/warehouse-fulfillment/) |

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/Nitin172503/warehouse-fulfillment)

## Quick start (local)

Needs Python 3.11+ with [uv](https://docs.astral.sh/uv/), Node 20+, and PostgreSQL 14+ (SQLite works for a quick try).

```bash
uv sync
cp .env.example .env            # then set WMS_DATABASE_URL and WMS_SECRET_KEY
createdb wms_dev                # if using PostgreSQL
npm --prefix frontend ci && npm --prefix frontend run build
uv run wms serve                # → http://127.0.0.1:8000  (API docs at /api/docs)
```

The first start applies database migrations and loads starter data: 3 warehouses with 64 bins
and 3 robots each, 12 products, opening stock, and 8 weeks of sales history for the forecaster.
With `WMS_DEMO=1` the sign-in page offers one-click demo accounts for each role.

Create your own administrator (works with or without demo mode):

```bash
uv run wms create-admin --email you@company.com --name "Your Name"
```

or set `WMS_ADMIN_EMAIL`, `WMS_ADMIN_PASSWORD` (10+ characters) and optionally `WMS_ADMIN_NAME`; the
account is created on the next start if it doesn't exist. Change the password afterwards on the Account
page. In demo mode the public demo accounts can't change or create administrators.

**Front-end development** with hot reload: run `uv run wms serve` and, in another terminal,
`npm --prefix frontend run dev`, then open http://localhost:5173 (API calls are proxied).

**Everything in Docker:** `docker compose up --build` starts PostgreSQL and the app on port 8000.

## What it does

| Page | |
|---|---|
| **Dashboard** | KPIs (orders, shipping time, backorders, robots, stock value), orders per day, what needs attention, recent activity |
| **Orders** | Search and filter; order details with progress, picks per site and bin, and full history; place, cancel, ship; confirm hand picks |
| **Inventory** | Stock per product per site (sortable, filter by site, shareable links), bins with fill level and last count, the movement ledger with filters and paging, CSV export/import, scan-or-type lookup, alerts |
| **Product page** | Stock over 30 days, bins with count and move actions, reorder settings (lead time, service level), open orders and purchase orders, count history |
| **Stock counts** | Daily blind cycle counts (phone-friendly), approvals for large differences, history, inventory accuracy |
| **Warehouses & robots** | Live floor plans with robots driving their routes; take a site offline or bring it back; add warehouses |
| **Purchase orders** | Draft → approve → receive (including partial deliveries); the agent's reasoning for each draft |
| **Forecasting** | History and 28-day forecast per product with a 95% range, model error vs a naive baseline, reorder check per site |
| **Products / Users / Activity** | Catalog; accounts and roles; an append-only log of every decision by people and agents |

**Roles.** *Viewer* reads everything. *Operator* also places orders, receives deliveries, counts and
moves stock and confirms picks. *Manager* also approves purchase orders and large count differences,
imports counts, sets bin capacity, takes sites offline, edits products and runs forecasts. *Admin* can do
everything, including users, warehouses and system settings. Enforced on the server; the UI hides what
you can't do.

### Accounts and sign-in

| Page | Who it's for |
|---|---|
| `/login` | Everyone. Links to "Forgot your password?" and "Request an account" |
| `/admin/login` | Administrators only; anyone else is turned away with a pointer to `/login` |
| `/signup` | Request an account. An admin approves it on the Users page and picks the role (admins can turn requests off in Settings) |
| `/forgot` | Asks an admin for a reset link (shown on the Users page and the dashboard) |
| `/invite/<token>`, `/reset/<token>` | One-time links: choose a password and get signed in |

- **Adding people:** Users → Add user → *Invite link* (they choose their own password) or a temporary password.
  There's no email service, so the app shows you the link to send yourself. Links work once; invites expire
  after 7 days and reset links after 24 hours. Only a hash of each link is stored.
- **Sessions:** changing or resetting a password, or deactivating someone, signs that account out on every
  device. People can also "Sign out everywhere" from their Account page, and admins can do it for anyone.
- **Names:** admins can rename the roles in Settings → Role names (e.g. "Operator" → "Picker", "Admin" → "Owner");
  only the names change, not what each role can do. Admins can rename anyone on the Users page, and people
  can change their own name on the Account page.
- **Demo mode:** the shared demo accounts (password `warehouse-demo`) can't change or create real
  administrators, send links for them, or change sign-in settings.

### Inventory rules

- **Counts can't break promises.** If a count (by a person, a camera or a robot's short pick) leaves a bin
  with fewer units than are promised to orders, the newest promises are released and those orders are
  re-planned at once, so no robot is sent for stock that isn't there.
- **No lost updates.** A count says which number the person saw; if the bin changed meanwhile, it's refused
  with the current number. Stock rows are always re-read under a row lock before they change.
- **Reasons and approvals.** Every difference needs a reason (damaged, lost, found, miscount, expired, other).
  Operators' differences above a limit (default 10 units or $500, set by an admin) wait for a manager;
  rejecting one schedules a recount.
- **Cycle counting.** Each day a few bins per site are scheduled: fast movers, bins not counted for a while,
  and bins where a camera or robot recently disagreed come first. Counts are blind, and a first count that
  differs is counted again before it's accepted. Accuracy (share of counts that matched) is on the dashboard.
- **Transfers** move only unpromised units between bins or sites, as a balanced pair of ledger entries.
- **Bin capacity.** Receipts fill a product's bins up to capacity, then spill into empty bins; transfers
  can't overfill a bin.

### The agents and devices

- **Fulfillment agent** routes each order to the cheapest site that can ship all of it
  (distance × shipping rate + robot backlog), otherwise splits it greedily, otherwise backorders.
  It re-plans when a site goes offline, when a robot finds a bin short, and when stock arrives.
- **Robots** take queued pick jobs, plan nearest-neighbour tours with A*, pick at each stop, and
  return to the dock; they charge when the battery runs low. With real robots, set
  `WMS_SIMULATE_ROBOTS=0` and have the fleet manager call `POST /api/allocations/{id}/pick`.
- **Shelf cameras** post counts to `POST /api/vision/observations`. A count only changes stock when
  it's confident and the same different number is seen twice in a row.
- **Forecasting + replenishment agent** retrain nightly on daily demand (ridge regression with trend,
  weekday and lag features), then draft purchase orders where a site's stock position falls below
  its reorder point (lead-time demand + safety stock at a 95% service level). Managers approve them.
- **Demo autopilot** (demo mode only) generates customer orders, simulates shrinkage and cameras,
  and stands in for the people who ship orders and approve or receive purchase orders.

## Architecture

```
React (Vite, TanStack Query) ──HTTP /api──► FastAPI routers ──► services ──► SQLAlchemy ──► PostgreSQL
        ▲                                         │   (fulfillment, picking, purchasing,
        └──────── WebSocket /api/ws ◄── hub ◄─────┘    forecasting, vision, inventory)
                  "something changed" events            ▲
                  published after each commit           │
                                     background worker ─┘  robots · backorder retries · nightly forecast · demo
```

- **Stock integrity.** `stock` holds current on-hand/reserved per bin; `stock_movements` is the
  append-only ledger that explains every unit (receipts, picks, counts, camera fixes). Both change in
  one transaction, and reservations lock rows (`SELECT … FOR UPDATE`) so two orders can't promise the
  same units. A test checks that the ledger always sums to the shelf.
- **Auth.** bcrypt password hashes; a signed JWT in an HttpOnly, SameSite=Lax cookie; state-changing
  requests must be JSON (blocks CSRF from cross-site forms); a login throttle; bearer tokens
  (`POST /api/auth/token`) for scripts and devices.
- **Live updates.** Services queue events on the database session; they are pushed over the
  WebSocket only after the transaction commits, and the UI refetches what's on screen.
- **Background worker.** Runs in the web process by default (one free instance is enough). To scale
  out, run `uv run wms worker` separately and set `WMS_RUN_WORKER=0` on web instances.

| Path | |
|---|---|
| `src/wms/models.py` | Tables: users, warehouses, locations, products, stock, stock_movements, stock_counts, orders, order_lines, allocations, pick_jobs, robots, purchase_orders, po_lines, vision_observations, demand_history, forecasts, audit_log |
| `src/wms/services/` | Business logic: `fulfillment`, `picking`, `inventory`, `counting`, `purchasing`, `forecasting`, `vision`, `demo`, `seed` |
| `src/wms/routers/` | HTTP API (OpenAPI docs at `/api/docs`) |
| `src/wms/worker.py`, `realtime.py`, `security.py` | Background jobs, WebSocket hub, auth |
| `migrations/` | Alembic schema migrations |
| `frontend/src/` | React app: `pages/`, `components/`, `api.ts`, `auth.tsx`, `realtime.ts` |
| `src/warehouse/` | Simulation engine (A*, forecaster, camera model) reused by the app, plus the simulator |

## Configuration

All settings are environment variables (or a `.env` file):

| Variable | Default | |
|---|---|---|
| `WMS_DATABASE_URL` | `sqlite:///./wms.db` | `postgresql://user:pass@host/db` in production; falls back to `DATABASE_URL` if unset |
| `WMS_SECRET_KEY` | dev-only value | **Set in production**: signs session tokens |
| `WMS_COOKIE_SECURE` | `0` | `1` when served over HTTPS (the Docker image defaults to `1`) |
| `WMS_DEMO` | `0` | Demo accounts, generated orders, simulated cameras, autopilot |
| `WMS_RUN_WORKER` | `1` | Run background jobs in this process |
| `WMS_SIMULATE_ROBOTS` | `1` | Built-in robot fleet; `0` when a real fleet manager confirms picks |
| `WMS_ACCESS_TOKEN_MINUTES` | `720` | Session length |
| `WMS_ADMIN_EMAIL` / `WMS_ADMIN_PASSWORD` / `WMS_ADMIN_NAME` | – | Create this administrator on start-up if missing |
| `WMS_EMAIL_API_KEY` / `WMS_EMAIL_FROM` | – | [Resend](https://resend.com) key and sender: invites, reset links, account-request alerts and a daily summary are emailed. Without them links are shown on screen |
| `WMS_PUBLIC_URL` | – | The app's public address, used for links in emails |

## Tests

```bash
uv run pytest                                                          # everything, on SQLite
WMS_TEST_DATABASE_URL=postgresql://localhost/wms_test uv run pytest tests/wms   # back end on PostgreSQL
npm --prefix frontend run build                                        # type-check + build the UI
```

CI (`.github/workflows/ci.yml`) runs migrations and the suite against PostgreSQL 16, builds the
front end, and builds the Docker image.

## Deploying (free: Render + Neon)

1. Create a free PostgreSQL database at [neon.tech](https://neon.tech) and copy its **pooled** connection string
   (the host contains `-pooler`). The app uses it for normal traffic and switches to the direct connection by
   itself for migrations. With the Neon CLI: `neon init` links this repo (`.neon`, `neon.ts`) and `neon deploy`
   pulls `DATABASE_URL` into `.env`.
2. Click **Deploy to Render** above (or Render → New → Blueprint → this repo). Paste the Neon string as
   `WMS_DATABASE_URL`, and your email and a password (10+ characters) as `WMS_ADMIN_EMAIL` and
   `WMS_ADMIN_PASSWORD`. Render generates `WMS_SECRET_KEY` and builds the Docker image.
3. Open the `onrender.com` URL and sign in with your admin email. Migrations and starter data load on the
   first start.

**Demo mode.** The blueprint sets `WMS_DEMO=0`: only your admin and the people you add can sign in. Setting
`WMS_DEMO=1` turns on a public showcase (shared demo accounts, generated customer orders, simulated cameras and
shrinkage, the autopilot). Turning it off again disables the demo accounts and ends their sessions; your data
stays. Robots keep running unless `WMS_SIMULATE_ROBOTS=0` (then people pick with the Scanner page).

**Before real people use it**, work through [docs/GO-LIVE.md](docs/GO-LIVE.md): auto-deploy, environment,
admin password, email, your data, people, backups, and what the free plan's sleeping means. Free Render
instances sleep after ~15 idle minutes, and the background worker pauses while asleep.

**Help for users.** The app has a **Help** page (in the menu, or ⌘K → "help") with step-by-step guides for
everyday jobs, filtered to what each person's role can do.

## The simulator

`src/warehouse` is the original discrete-time simulation of the same network. It runs as a CLI
(`uv run warehouse-sim --days 14`), as a small FastAPI app (`uv run uvicorn warehouse.api:app`), and
in the browser through Pyodide. GitHub Pages publishes it on every push to `main` (scenario editor,
share links, progress saved in the browser).

## Known limits / next steps

- Robots don't avoid each other (no multi-robot path reservation); one order per trip (no batch picking).
- Bin capacity is in units (not volume or weight); no slotting optimisation; transfers between sites are instant (no in-transit stock).
- Shipping cost is straight-line distance; no carrier integration, shipping labels or cut-off times.
- Lots and expiry dates are tracked per bin. Serial numbers are not tracked.
- Single-tenant: one company per deployment.
