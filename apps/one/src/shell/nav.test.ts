import { describe, expect, it } from "vitest";
import { matchRoute } from "~/lib/routes";
import { areaOf, currentItem, NAV_AREAS, visibleAreas, type NavArea } from "./nav";

const NAV = ["today", "inbox", "sales", "products", "operations", "finance", "settings"].map((key) => ({ key }));

/** Every permission the menu could ask for, so only the menu's own rules decide what shows. */
const EVERYTHING = new Set([
  "sales.quote.read",
  "sales.sample.read",
  "orders.sales_order.read",
  "parties.party.read",
  "marketplaces.channel.read",
  "catalogue.product.read",
  "pricing.price.read",
  "cutting.calculation.run",
  "inventory.stock.read",
  "production.work_order.read",
  "procurement.purchase_order.read",
  "challans.challan.read",
  "quality.inspection.read",
  "logistics.shipment.read",
  "finance.invoice.read",
  "audit.log.read",
]);

const labels = (areas: readonly NavArea[], id: NavArea["id"]) => areas.find((area) => area.id === id)?.items.map((item) => item.label) ?? [];
const allHrefs = NAV_AREAS.flatMap((area) => area.items.map((item) => String(item.href).split("?")[0]));

describe("the Phase 1 menu (2026-12-12)", () => {
  it("leaves dispatch, messages, quality, reservations, taxonomy and credit notes out", () => {
    for (const hidden of ["/operations/dispatch", "/sales/customer-messages", "/operations/quality", "/operations/reservations", "/products/taxonomy", "/finance/credit-notes"]) {
      expect(allHrefs).not.toContain(hidden);
      // The pages themselves stay registered and open by URL.
      expect(matchRoute(hidden)).not.toBeNull();
    }
  });

  it("also leaves production, cut plans, completeness and finance exceptions out (2026-12-14)", () => {
    for (const hidden of ["/operations/production/work-orders", "/operations/cutting", "/products/completeness", "/finance/exceptions"]) {
      expect(allHrefs).not.toContain(hidden);
      expect(matchRoute(hidden)).not.toBeNull();
    }
  });

  it("shows the two kinds of product and the yield calculator in the Products group", () => {
    const areas = visibleAreas(NAV, EVERYTHING);
    expect(labels(areas, "products")).toEqual(["Products", "Custom products", "Yield calculator"]);
    expect(labels(areas, "sales")).not.toContain("Custom products");
  });

  it("puts proforma invoices next to quotations, before orders", () => {
    const sales = labels(visibleAreas(NAV, EVERYTHING), "sales");
    expect(sales.indexOf("Proforma invoices")).toBe(sales.indexOf("Quotations") + 1);
    expect(sales.indexOf("Orders")).toBe(sales.indexOf("Proforma invoices") + 1);
  });

  it("every menu entry points at a registered route", () => {
    for (const href of allHrefs) expect(matchRoute(href ?? ""), href).not.toBeNull();
  });
});

describe("the Admin group", () => {
  it("lists the activity log only for people who may read it", () => {
    const withAudit = visibleAreas(NAV, EVERYTHING).find((area) => area.id === "settings");
    expect(withAudit?.groupLabel).toBe("Admin");
    expect(withAudit?.items.map((item) => item.href)).toEqual(["/settings/audit"]);

    // audit.trace.read also starts with "audit." but is not the activity log.
    const withoutAudit = new Set([...EVERYTHING].filter((key) => key !== "audit.log.read").concat("audit.trace.read"));
    expect(visibleAreas(NAV, withoutAudit).find((area) => area.id === "settings")?.items).toEqual([]);
  });
});

describe("the yield calculator", () => {
  it("needs the cutting calculation permission", () => {
    const withoutCutting = new Set([...EVERYTHING].filter((key) => !key.startsWith("cutting.")));
    expect(labels(visibleAreas(NAV, withoutCutting), "products")).not.toContain("Yield calculator");
  });
});

describe("stock by stage (December 2026, L3)", () => {
  it("sits right after Stock in the Operations group and lights up on its own page", () => {
    const operations = visibleAreas(NAV, EVERYTHING).find((area) => area.id === "operations")!;
    const items = operations.items.map((item) => item.label);
    expect(items.indexOf("Stock by stage")).toBe(items.indexOf("Stock") + 1);
    expect(currentItem(operations, "/operations/inventory/stages", new URLSearchParams())?.label).toBe("Stock by stage");
    expect(currentItem(operations, "/operations/inventory", new URLSearchParams())?.label).toBe("Stock");
  });

  it("needs stock read access", () => {
    const withoutStock = new Set([...EVERYTHING].filter((key) => !key.startsWith("inventory.")));
    expect(labels(visibleAreas(NAV, withoutStock), "operations")).not.toContain("Stock by stage");
  });
});

describe("warehouses (owner request, 2026-12-14)", () => {
  it("sits right after Stock by stage in the Operations group and lights up on its own page", () => {
    const operations = visibleAreas(NAV, new Set([...EVERYTHING, "procurement.payment.read"])).find((area) => area.id === "operations")!;
    const items = operations.items.map((item) => item.label);
    expect(items).toEqual(["Overview", "Stock", "Stock by stage", "Warehouses", "Purchasing", "Payables", "Challans"]);
    expect(currentItem(operations, "/operations/inventory/warehouses", new URLSearchParams())?.label).toBe("Warehouses");
    expect(areaOf("/operations/inventory/warehouses")).toBe("operations");
  });

  it("is listed for everyone with stock access, not only those who may add warehouses", () => {
    const readOnly = new Set(["inventory.stock.read"]);
    expect(labels(visibleAreas(NAV, readOnly), "operations")).toContain("Warehouses");
    const withoutStock = new Set([...EVERYTHING].filter((key) => !key.startsWith("inventory.")));
    expect(labels(visibleAreas(NAV, withoutStock), "operations")).not.toContain("Warehouses");
  });
});

describe("areaOf and currentItem", () => {
  it("files custom products under Products although their routes are in sales", () => {
    expect(areaOf("/sales/custom-products")).toBe("products");
    expect(areaOf("/sales/custom-products/0190d3a0-0000-7000-8000-000000000001")).toBe("products");
    expect(areaOf("/sales/quotes")).toBe("sales");
    expect(areaOf("/products/yield-calculator")).toBe("products");
  });

  it("lights the right entry", () => {
    const products = visibleAreas(NAV, EVERYTHING).find((area) => area.id === "products")!;
    const none = new URLSearchParams();
    expect(currentItem(products, "/products/yield-calculator", none)?.label).toBe("Yield calculator");
    expect(currentItem(products, "/sales/custom-products", none)?.label).toBe("Custom products");
    expect(currentItem(products, "/products/price-lists", none)?.label).toBe("Products"); // off the menu, under the catalogue
  });
});

describe("reimbursements and the profit and loss (December 2026, L6)", () => {
  it("lists both in the Finance group for finance and management", () => {
    const keys = new Set([...EVERYTHING, "finance.report.read", "expenses.claim.read", "expenses.claim.create"]);
    const finance = labels(visibleAreas(NAV, keys), "finance");
    expect(finance).toContain("Profit and loss");
    expect(finance).toContain("Reimbursements");
    expect(finance.indexOf("Reimbursements")).toBe(finance.indexOf("Profit and loss") + 1);
  });

  it("gives a member without finance keys a Finance group holding only their reimbursements", () => {
    const salesOnly = new Set(["sales.quote.read", "catalogue.product.read", "expenses.claim.read", "expenses.claim.create"]);
    const finance = visibleAreas(NAV, salesOnly).find((area) => area.id === "finance");
    expect(finance?.items.map((item) => item.label)).toEqual(["Reimbursements"]);
  });

  it("hides the profit and loss without the report permission", () => {
    expect(labels(visibleAreas(NAV, EVERYTHING), "finance")).not.toContain("Profit and loss");
  });

  it("still drops an area with nothing in reach", () => {
    expect(visibleAreas(NAV, new Set(["sales.quote.read"])).find((area) => area.id === "finance")).toBeUndefined();
  });
});
