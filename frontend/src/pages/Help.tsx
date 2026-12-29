import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { Search } from "lucide-react";
import { useAuth } from "../auth";
import { PageHead } from "../components/ui";
import type { Role } from "../types";

interface Topic { title: string; role: Role; link?: string; steps: string[]; words?: string }
interface Section { name: string; topics: Topic[] }

/** Short, task-by-task answers to "how do I…?". Each topic opens the page it talks about. */
const SECTIONS: Section[] = [
  {
    name: "Getting around",
    topics: [
      { title: "Find anything fast", role: "viewer", steps: [
        "Press ⌘K (Ctrl+K on Windows) or tap the magnifier to search pages, orders, products, bins and people.",
        "Type a few letters of what you want, then press Enter.",
      ], words: "search command palette shortcut keyboard" },
      { title: "Install the app on a phone or tablet", role: "viewer", steps: [
        "Android or Chrome: open the menu and choose Install app (or use the Install button at the bottom of the side menu).",
        "iPhone or iPad: open the site in Safari, tap Share, then Add to Home Screen.",
        "It opens full-screen like a normal app and shows a notice if you lose signal.",
      ], words: "pwa phone mobile home screen offline" },
      { title: "Alerts and live updates", role: "viewer", steps: [
        "The bell shows things that need attention: low stock, expiring lots, counts waiting for approval and more.",
        "Pages update by themselves while the green Live light at the bottom of the menu is on.",
      ], words: "notifications bell live" },
      { title: "Change your password or theme", role: "viewer", link: "/account", steps: [
        "Open Account from the person icon at the bottom of the menu to change your name or password.",
        "The sun, screen and moon buttons switch between light, automatic and dark colours.",
      ], words: "password profile dark light theme" },
    ],
  },
  {
    name: "Orders and customers",
    topics: [
      { title: "Take a customer order", role: "operator", link: "/orders?new=1", steps: [
        "Open Orders and choose New order, or press ⌘K and type “new order”.",
        "Pick the customer (or add one), add the products and quantities, and save.",
        "The system picks the best warehouse, reserves the stock and sends it to picking. If stock is short, the order waits as a backorder and is filled when stock arrives.",
      ], words: "sell sale new order backorder" },
      { title: "Print a packing slip", role: "viewer", link: "/orders", steps: [
        "Open the order in Orders and choose Packing slip, then print it from your browser.",
      ], words: "slip print invoice" },
      { title: "Handle a return", role: "operator", link: "/returns", steps: [
        "Open Returns and start a return for the order when the customer asks.",
        "When the parcel arrives, check each unit in: put it back on a shelf, or scrap it if it is damaged.",
      ], words: "rma refund send back restock scrap" },
    ],
  },
  {
    name: "Stock in and out",
    topics: [
      { title: "Order stock from a supplier", role: "operator", link: "/purchasing", steps: [
        "The replenishment agent drafts purchase orders from the forecast; you can also create one yourself.",
        "A manager checks the draft and approves it. Approved orders appear on Receiving until they arrive.",
      ], words: "po purchase order supplier restock buy" },
      { title: "Receive a delivery", role: "operator", link: "/receiving", steps: [
        "Open Receiving and choose the purchase order that arrived.",
        "Enter how many good and damaged units came. For products that track expiry, type the lot code and the expiry date from the label.",
        "Press Receive and put the stock on the shelves the screen lists. Waiting backorders are filled straight away.",
      ], words: "inbound delivery dock arrival put away damaged lot" },
      { title: "Track lots and expiry dates", role: "manager", link: "/expiry", steps: [
        "In Products, edit a product and turn on Track expiry dates.",
        "From then on, receiving asks for the lot and expiry date, and orders always ship the soonest-expiring stock first and never expired stock.",
        "The Expiry dates page lists what is expired or expiring soon. Managers can tick expired lots and write them off; they show in the Shrink report as Expired.",
      ], words: "lot batch expiry expired best before use by fefo write off" },
      { title: "Use the scanner", role: "operator", link: "/scan", steps: [
        "Open Scanner on a phone and point the camera at a bin or product label, or use any USB or Bluetooth barcode scanner.",
        "Print labels for shelves and products from Labels.",
      ], words: "barcode camera scan label print" },
    ],
  },
  {
    name: "Keeping stock accurate",
    topics: [
      { title: "Count stock", role: "operator", link: "/counts", steps: [
        "Open Stock counts. A few bins are suggested every day so the whole warehouse is counted over time without shutting down.",
        "Count a single bin or a whole aisle, type what you find, and submit.",
        "Big differences wait for a manager to approve them. Managers can also import counts from a spreadsheet (CSV).",
      ], words: "cycle count stocktake aisle bin csv import" },
      { title: "See what went missing", role: "viewer", link: "/shrink", steps: [
        "The Shrink report totals stock lost or found by reason (damaged, expired, miscounted and so on) and its value at cost.",
      ], words: "loss shrinkage missing damaged theft variance" },
      { title: "Look up a product's history", role: "viewer", link: "/inventory", steps: [
        "Open Inventory and choose a product to see where it is, what is reserved, and every movement in and out with who did it and why.",
      ], words: "stock history ledger movements bin location" },
    ],
  },
  {
    name: "Planning and reports",
    topics: [
      { title: "Read the demand forecast", role: "viewer", link: "/forecasting", steps: [
        "Forecasting shows expected daily demand per product. Purchase order drafts are based on it.",
      ], words: "forecast demand predict" },
      { title: "Download reports", role: "viewer", link: "/reports", steps: [
        "Reports has stock value, accuracy and order performance, with CSV and print-friendly versions.",
      ], words: "report csv pdf export analytics" },
      { title: "Back up your data", role: "manager", link: "/backup", steps: [
        "Backup & export downloads a full copy of the warehouse data, or a single table for a spreadsheet.",
        "Download a backup regularly (for example weekly) and keep it somewhere safe.",
      ], words: "backup download export excel xlsx zip" },
      { title: "See who changed what", role: "viewer", link: "/activity", steps: [
        "The Activity log keeps every change by people and agents, with the reason. Nothing is ever deleted from it.",
      ], words: "audit history log who" },
    ],
  },
  {
    name: "Running the system",
    topics: [
      { title: "Add people", role: "admin", link: "/users?add=1", steps: [
        "Open Users and choose Invite. Pick their role: Viewer (look only), Operator (day-to-day work), Manager (approvals, write-offs, backups) or Administrator (people and settings).",
        "Send them the invite link (emailed for you if email is set up). They choose their own password.",
        "People can also ask for an account from the sign-in page; you approve them in Users.",
      ], words: "invite user team role permission access" },
      { title: "Let visitors look around", role: "admin", link: "/settings", steps: [
        "In Settings, under Sign-in, turn on “Let anyone look around as a guest”. A guest button appears on the sign-in page.",
        "Guests can't change or download anything. Names, contact details and notes are hidden; stock, costs, orders and reports are visible.",
        "Turn it off again at any time. Guests who are looking around lose access straight away.",
      ], words: "guest visitor public demo view only share" },
      { title: "Set the rules", role: "admin", link: "/settings", steps: [
        "Settings holds which count differences need approval, how many bins to count each day, when to flag old counts, and how early to warn about expiry.",
      ], words: "settings rules approval threshold" },
      { title: "Products and warehouses", role: "manager", link: "/products", steps: [
        "Products is the catalog: name, cost, supplier lead time and whether it tracks expiry.",
        "Warehouses & robots shows each site's floor plan with bins shaded by stock level.",
      ], words: "catalog sku product warehouse site bin" },
    ],
  },
];

const ROLE_NAMES: Record<Role, string> = { viewer: "everyone", operator: "operators", manager: "managers", admin: "administrators" };

export function HelpPage() {
  const { can, user } = useAuth();
  const [q, setQ] = useState("");
  const sections = useMemo(() => {
    const words = q.toLowerCase().split(/\s+/).filter(Boolean);
    const match = (t: Topic) => {
      const text = `${t.title} ${t.steps.join(" ")} ${t.words ?? ""}`.toLowerCase();
      return words.every((w) => text.includes(w));
    };
    return SECTIONS.map((s) => ({ ...s, topics: s.topics.filter((t) => can(t.role) && !(user?.guest && t.link === "/account") && match(t)) })).filter((s) => s.topics.length);
  }, [q, can, user]);

  return (
    <>
      <PageHead title="Help" subtitle="How to do the everyday jobs, step by step. Only what your role can do is shown." />
      <label className="search help-search">
        <Search aria-hidden />
        <input value={q} onChange={(e) => setQ(e.target.value)} className="input" placeholder="What do you want to do? e.g. receive, count, expiry" aria-label="Search help" autoFocus />
      </label>
      {sections.length === 0 && <div className="card"><p style={{ margin: 0 }}>Nothing matches “{q}”. Try a shorter word, or press ⌘K to search the whole app.</p></div>}
      {sections.map((s) => (
        <section key={s.name} className="help-section">
          <h2>{s.name}</h2>
          <div className="help-grid">
            {s.topics.map((t) => (
              <article key={t.title} className="card help-topic">
                <h3>{t.title}</h3>
                <ol>{t.steps.map((step) => <li key={step}>{step}</li>)}</ol>
                <div className="help-foot">
                  {t.role !== "viewer" && <span className="muted">For {ROLE_NAMES[t.role]}</span>}
                  {t.link && <Link to={t.link}>Open the page →</Link>}
                </div>
              </article>
            ))}
          </div>
        </section>
      ))}
    </>
  );
}
