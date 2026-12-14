import { describe, expect, it } from "vitest";
import { blockedListings, demoBannerText, EXTERNAL_ID_LABEL, liveReadiness, noWarehouseText } from "./readiness";

describe("marketplace live readiness", () => {
  it("shows credentials only for platforms with a live adapter", () => {
    expect(liveReadiness({ kind: "amazon", live_available: true })).toEqual({ ready: true, label: "Live credentials set" });
    expect(liveReadiness({ kind: "flipkart", live_available: false })).toEqual({ ready: false, label: "Waiting for API keys" });
    expect(liveReadiness({ kind: "pepperfry", live_available: false })).toBeNull();
    expect(liveReadiness({ kind: "website", live_available: true })).toBeNull();
  });

  it("explains in Demo what Live is waiting for", () => {
    expect(demoBannerText({ kind: "flipkart", live_available: false, name: "Flipkart" })).toContain("waiting for the Flipkart Seller API keys");
    expect(demoBannerText({ kind: "amazon", live_available: true, name: "Amazon India" })).toContain("switch this channel to Live");
    expect(demoBannerText({ kind: "pepperfry", live_available: false, name: "Pepperfry" })).toContain("stays in Demo");
  });

  it("lists the listings that cannot be sent and names the platform id", () => {
    const rows = [
      { channel_sku: "A", is_active: true, push_stock: true, push_blocker: "Add the Flipkart FSN to send stock" },
      { channel_sku: "B", is_active: true, push_stock: false, push_blocker: "Add the Flipkart FSN to send stock" },
      { channel_sku: "C", is_active: true, push_stock: true, push_blocker: null },
      { channel_sku: "D", is_active: false, push_stock: true, push_blocker: "Add the Flipkart FSN to send stock" },
    ];
    expect(blockedListings(rows).map((r) => r.channel_sku)).toEqual(["A"]);
    expect(EXTERNAL_ID_LABEL.flipkart).toBe("FSN");
    expect(EXTERNAL_ID_LABEL.amazon).toBe("ASIN");
  });

  it("says where the missing warehouse comes from", () => {
    for (const canManage of [true, false]) {
      expect(noWarehouseText(canManage)).toMatch(/^Add the warehouse your online orders ship from; Amazon, Flipkart, Pepperfry and Website then appear here in Demo mode/);
    }
    expect(noWarehouseText(true)).toContain("Warehouses screen");
    expect(noWarehouseText(false)).toContain("ask them to add it");
    expect(noWarehouseText(false)).not.toContain("administrator");
  });
});
