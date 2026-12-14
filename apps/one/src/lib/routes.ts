/**
 * The route manifest for this app: the shared manifest (`@/lib/routes`, which also drives the old app and its tests)
 * plus the screens that exist only here, the CRM programme's new modules. Import routing helpers from this module,
 * never from `@/lib/routes` directly, so the new screens are matched, permission-checked and shown in navigation.
 */

import {
  canAccessRoute,
  compileRoutePattern,
  contextRoutesFor as baseContextRoutesFor,
  matchRoute as baseMatchRoute,
  routes as baseRoutes,
  type AreaId,
  type RouteDefinition,
} from "@/lib/routes";

export { canAccessRoute, type AreaId, type RouteDefinition };

/** Screens added by the CRM programme (docs/superpowers/specs/2026-11-25-*.md). */
export const extraRoutes: readonly RouteDefinition[] = [
  {
    id: "sales-proforma-invoices",
    path: "/sales/proforma-invoices",
    label: "Proforma invoices",
    area: "sales",
    navGroup: "context",
    mobileTab: "work",
    requiredPermission: "sales.",
    access: "session",
  },
  {
    id: "sales-proforma-invoice",
    path: "/sales/proforma-invoices/[proformaId]",
    label: "Proforma invoice",
    area: "sales",
    navGroup: null,
    mobileTab: "work",
    requiredPermission: "sales.",
    access: "session",
  },
  {
    id: "sales-marketplaces",
    path: "/sales/marketplaces",
    label: "Marketplaces",
    area: "sales",
    navGroup: "context",
    mobileTab: "work",
    requiredPermission: "marketplaces.",
    access: "session",
  },
  {
    id: "sales-marketplace",
    path: "/sales/marketplaces/[channelId]",
    label: "Marketplace",
    area: "sales",
    navGroup: null,
    mobileTab: "work",
    requiredPermission: "marketplaces.",
    access: "session",
  },
  {
    id: "operations-stock-categories",
    path: "/operations/inventory/categories",
    label: "Stock by category",
    area: "operations",
    navGroup: null,
    mobileTab: "work",
    requiredPermission: "inventory.",
    access: "session",
  },
  {
    // December 2026 scope (docs/superpowers/specs/2026-12-12-december-scope-design.md, L3): board, WIP, finished.
    id: "operations-stock-stages",
    path: "/operations/inventory/stages",
    label: "Stock by stage",
    area: "operations",
    navGroup: null,
    mobileTab: "work",
    requiredPermission: "inventory.",
    access: "session",
  },
  {
    // Owner request 2026-12-14: add and edit warehouses (inventory.warehouse.manage); everyone with stock access sees the list.
    id: "operations-warehouses",
    path: "/operations/inventory/warehouses",
    label: "Warehouses",
    area: "operations",
    navGroup: null,
    mobileTab: "work",
    requiredPermission: "inventory.",
    access: "session",
  },
  {
    id: "operations-factory-orders",
    path: "/operations/inventory/factory-orders",
    label: "Factory orders",
    area: "operations",
    navGroup: null,
    mobileTab: "work",
    requiredPermission: "procurement.",
    access: "session",
  },
  {
    id: "operations-purchasing-payables",
    path: "/operations/purchasing/payables",
    label: "Payables",
    area: "operations",
    navGroup: "context",
    mobileTab: "work",
    requiredPermission: "procurement.payment.",
    access: "session",
  },
  {
    id: "print-purchase-order",
    path: "/print/purchase-orders/[poId]",
    label: "Purchase order print view",
    area: "operations",
    navGroup: null,
    mobileTab: "work",
    requiredPermission: "procurement.",
    access: "session",
  },
  {
    id: "products-new-design",
    path: "/products/new-design",
    label: "Add a design",
    area: "products",
    navGroup: null,
    mobileTab: "work",
    requiredPermission: "catalogue.",
    access: "session",
  },
  {
    // December 2026 scope (docs/superpowers/specs/2026-12-12-december-scope-design.md, L7): pieces per sheet.
    id: "products-yield-calculator",
    path: "/products/yield-calculator",
    label: "Yield calculator",
    area: "products",
    navGroup: null,
    mobileTab: "work",
    requiredPermission: "cutting.calculation.",
    access: "session",
  },
  {
    // December 2026 scope (docs/superpowers/specs/2026-12-12-december-scope-design.md, L6): every member's own
    // expense claims, and the approve / pay lists for those who decide and pay.
    id: "finance-reimbursements",
    path: "/finance/reimbursements",
    label: "Reimbursements",
    area: "finance",
    navGroup: null,
    mobileTab: "work",
    requiredPermission: "expenses.claim.",
    access: "session",
  },
  {
    // December 2026 scope (L6): the profit and loss by month.
    id: "finance-pnl",
    path: "/finance/pnl",
    label: "Profit and loss",
    area: "finance",
    navGroup: null,
    mobileTab: "work",
    requiredPermission: "finance.report.",
    access: "session",
  },
];

const compiledExtra = extraRoutes.map((route) => ({ route, pattern: compileRoutePattern(route.path) }));

/** The route definition for a pathname: this app's own screens first, then the shared manifest. */
export function matchRoute(pathname: string): RouteDefinition | null {
  const clean = pathname.split(/[?#]/, 1)[0] || "/";
  for (const { route, pattern } of compiledExtra) {
    if (pattern.test(clean)) return route;
  }
  return baseMatchRoute(pathname);
}

/** The area's sub-navigation entries: the shared ones, then this app's own. */
export function contextRoutesFor(area: AreaId): RouteDefinition[] {
  return [...baseContextRoutesFor(area), ...extraRoutes.filter((route) => route.navGroup === "context" && route.area === area)];
}

/** Every route this app knows: the shared manifest plus its own screens. */
export const routes: readonly RouteDefinition[] = [...baseRoutes, ...extraRoutes];
