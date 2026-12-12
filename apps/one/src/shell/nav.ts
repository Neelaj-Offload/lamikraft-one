/**
 * The information architecture of Lamikraft One.
 *
 * The left-side menu is FLAT: every screen is a top-level link, categorised under a plain group
 * heading (Sales, Products, Operations, Finance). Groups are headings, not parents: nothing
 * expands, collapses or nests (owner's instruction, 2026-11-12).
 *
 * Areas come from the session bootstrap (only authorised, switched-on areas are offered) and each
 * link is checked against the shared route manifest, so navigation never shows a dead or forbidden
 * link. Labels use the team's own vocabulary (docs/meetings): leads, customers, quotations, stock.
 *
 * Phase 1 (meetings of 2026-12-12) keeps dispatch, messages, quality, reservations, taxonomy and credit
 * notes out of the menu. Their routes stay registered, so the pages still open by URL for anyone with
 * the permission; nothing here links to them.
 */

import type { Route } from "next";
import { canAccessRoute, matchRoute, type AreaId } from "~/lib/routes";
import type { NavEntry } from "@/lib/session/types";
import type { IconName } from "~/ui/icon";

export interface NavItem {
  label: string;
  icon: IconName;
  href: Route;
  /** Path used for the permission check and for "is this the current page". Defaults to href without its query. */
  path?: string;
  /** Query pairs that must all match for this item to be current (e.g. Leads versus Customers). */
  query?: Readonly<Record<string, string>>;
  /** Extra path prefixes that also belong to this item (detail and child screens). */
  also?: readonly string[];
  /** Current only on exactly this path (a group's overview), never on its child screens. */
  exact?: boolean;
  /** A permission key the person must hold exactly, on top of the route's own check. */
  permission?: string;
}

export interface NavArea {
  id: Exclude<AreaId, "auth" | "hub">;
  label: string;
  icon: IconName;
  href: Route;
  /** One line that says what the area is for; shown on hubs and the phone Work screen. */
  blurb: string;
  /** The heading of the area's group in the menu, when it differs from the area's name. */
  groupLabel?: string;
  /** The area's screens, all at one level. Where the area has a landing screen it is the first item. */
  items: readonly NavItem[];
}

export const NAV_AREAS: readonly NavArea[] = [
  { id: "today", label: "Today", icon: "home", href: "/today", blurb: "What needs you now, and what changed overnight.", items: [] },
  { id: "inbox", label: "Inbox", icon: "inbox", href: "/inbox", blurb: "Approvals, exceptions and conversations waiting on you.", items: [] },
  {
    id: "sales",
    label: "Sales",
    icon: "handshake",
    href: "/sales",
    blurb: "From first enquiry to confirmed order.",
    items: [
      { label: "Overview", icon: "handshake", href: "/sales", exact: true },
      { label: "Leads", icon: "userPlus", href: "/sales/parties?status=prospect" as Route, path: "/sales/parties", query: { status: "prospect" } },
      { label: "Customers", icon: "users", href: "/sales/parties?status=active" as Route, path: "/sales/parties" },
      { label: "Enquiries", icon: "mail", href: "/sales/enquiries" },
      { label: "Quotations", icon: "fileText", href: "/sales/quotes" },
      { label: "Proforma invoices", icon: "receipt", href: "/sales/proforma-invoices" as Route },
      { label: "Orders", icon: "cart", href: "/sales/orders" },
      { label: "Samples", icon: "packageOpen", href: "/sales/samples" },
      { label: "Marketplaces", icon: "cart", href: "/sales/marketplaces" as Route },
    ],
  },
  {
    id: "products",
    label: "Products",
    icon: "box",
    href: "/products",
    blurb: "The catalogue: designs, decors, sizes and prices.",
    items: [
      // The two kinds of product (2026-12-12): catalogue products and custom (made-to-order) products.
      { label: "Products", icon: "box", href: "/products", also: ["/products/"] },
      { label: "Custom products", icon: "shapes", href: "/sales/custom-products" },
      { label: "Price lists", icon: "tag", href: "/products/price-lists" },
      { label: "Completeness", icon: "clipboardCheck", href: "/products/completeness" },
      { label: "Yield calculator", icon: "calculator", href: "/products/yield-calculator" as Route },
    ],
  },
  {
    id: "operations",
    label: "Operations",
    icon: "factory",
    href: "/operations",
    blurb: "Stock, production, purchasing and challans.",
    items: [
      { label: "Overview", icon: "factory", href: "/operations", exact: true },
      { label: "Stock", icon: "warehouse", href: "/operations/inventory" },
      // December 2026 scope (L3): boards, work in progress and finished goods, and where each is held.
      { label: "Stock by stage", icon: "layers", href: "/operations/inventory/stages" as Route },
      { label: "Production", icon: "hammer", href: "/operations/production/work-orders", also: ["/operations/production"] },
      { label: "Cut plans", icon: "scissors", href: "/operations/cutting" },
      { label: "Purchasing", icon: "clipboard", href: "/operations/purchasing/orders", also: ["/operations/purchasing"] },
      { label: "Payables", icon: "wallet", href: "/operations/purchasing/payables" as Route },
      { label: "Challans", icon: "fileCheck", href: "/operations/challans" },
    ],
  },
  {
    id: "finance",
    label: "Finance",
    icon: "wallet",
    href: "/finance",
    blurb: "Invoices, receipts and what is still owed.",
    items: [
      { label: "Overview", icon: "wallet", href: "/finance", exact: true },
      { label: "Invoices", icon: "receipt", href: "/finance/invoices" },
      { label: "Receipts", icon: "banknote", href: "/finance/receipts" },
      { label: "Ageing", icon: "clock", href: "/finance/ageing" },
      { label: "Profit and loss", icon: "chartLine", href: "/finance/pnl" as Route },
      { label: "Reimbursements", icon: "creditCard", href: "/finance/reimbursements" as Route },
      { label: "Exceptions", icon: "alert", href: "/finance/exceptions" },
      { label: "Accounting sync", icon: "refresh", href: "/finance/accounting-sync" },
    ],
  },
  {
    id: "settings",
    label: "Settings",
    icon: "settings",
    href: "/settings",
    blurb: "Your profile, your team and how the workspace behaves.",
    // Settings itself is the link at the foot of the menu; its group lists the admin screens worth a top-level entry.
    groupLabel: "Admin",
    items: [{ label: "Activity log", icon: "history", href: "/settings/audit", permission: "audit.log.read" }],
  },
];

function pathOf(item: NavItem): string {
  return item.path ?? String(item.href).split("?")[0] ?? String(item.href);
}

function allowed(path: string, permissionKeys: ReadonlySet<string>): boolean {
  const route = matchRoute(path);
  return route !== null && canAccessRoute(route, permissionKeys);
}

function itemAllowed(item: NavItem, permissionKeys: ReadonlySet<string>): boolean {
  return (item.permission === undefined || permissionKeys.has(item.permission)) && allowed(pathOf(item), permissionKeys);
}

/** Areas and items this person may open, in display order. */
export function visibleAreas(nav: readonly NavEntry[], permissionKeys: ReadonlySet<string>): NavArea[] {
  const offered = new Set(nav.map((entry) => entry.key));
  const out: NavArea[] = [];
  for (const area of NAV_AREAS) {
    if (!offered.has(area.id)) continue;
    const items = area.items.filter((item) => itemAllowed(item, permissionKeys));
    // An area whose landing screen is out of reach still shows the screens that are in reach: every member files
    // reimbursements under Finance without holding any other finance key (December 2026, L6).
    if (!allowed(String(area.href), permissionKeys) && items.length === 0) continue;
    out.push({ ...area, items });
  }
  return out;
}

/**
 * The group that files a screen under a different area than the manifest gives it (Custom products are
 * sales routes, but the menu shows them with Products), or null.
 */
function claimedArea(pathname: string): NavArea["id"] | null {
  for (const area of NAV_AREAS) {
    for (const item of area.items) {
      if (item.exact) continue;
      const path = pathOf(item);
      if (matchRoute(path)?.area === area.id) continue;
      if (pathname === path || pathname.startsWith(`${path}/`)) return area.id;
    }
  }
  return null;
}

/** The area a pathname belongs to (the menu's grouping, else the manifest), or null for hubs and unknown paths. */
export function areaOf(pathname: string): NavArea["id"] | null {
  const claimed = claimedArea(pathname);
  if (claimed) return claimed;
  const area = matchRoute(pathname)?.area;
  if (!area || area === "auth" || area === "hub") return null;
  // Search and Activity sit under Today in the manifest; neither should light up Today.
  if (area === "today" && !(pathname === "/today" || pathname.startsWith("/today/"))) return null;
  return area;
}

/** The single current item of an area: the most specific match, where a query match beats a bare path. */
export function currentItem(area: NavArea, pathname: string, search: URLSearchParams): NavItem | null {
  let best: NavItem | null = null;
  let bestScore = -1;
  for (const item of area.items) {
    const path = pathOf(item);
    let hit: string | undefined;
    if (item.exact) {
      hit = pathname === path ? path : undefined;
    } else {
      hit = [path, ...(item.also ?? [])].find((prefix) => pathname === prefix || pathname.startsWith(prefix.endsWith("/") ? prefix : `${prefix}/`));
    }
    if (!hit) continue;
    const queryOk = !item.query || Object.entries(item.query).every(([key, value]) => search.get(key) === value);
    if (!queryOk) continue;
    // An exact path beats a prefix; a matching query adds weight; longer prefixes beat shorter ones.
    const score = hit.length + (pathname === path ? 1000 : 0) + (item.query ? 500 : 0);
    if (score > bestScore) {
      best = item;
      bestScore = score;
    }
  }
  return best;
}

export type PhoneTab = "today" | "inbox" | "work" | "more";

/** Which phone dock tab is lit for a pathname. */
export function phoneTabOf(pathname: string): PhoneTab | null {
  if (pathname === "/work") return "work";
  if (pathname === "/more") return "more";
  const tab = matchRoute(pathname)?.mobileTab;
  return tab ?? null;
}
