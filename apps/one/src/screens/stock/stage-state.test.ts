import { describe, expect, it } from "vitest";
import { groupDigits, stageHref, stageStateFrom, stockReportHref, unitsText } from "./stage-state";

const WH = "0190d3a0-0000-7000-8000-000000000001";
const VENDOR = "0190d3a0-0000-7000-8000-000000000002";

describe("stock by stage URL state", () => {
  it("round-trips every filter through the URL", () => {
    const state = stageStateFrom({ q: " walnut ", stage: "board", group: "vendor", warehouse: WH, vendor: VENDOR, offset: "50" });
    expect(state).toEqual({ q: " walnut ", stage: "board", group: "vendor", warehouse: WH, vendor: VENDOR, offset: 50 });
    const back = stageStateFrom(Object.fromEntries(new URLSearchParams(stageHref(state).split("?")[1])));
    expect(back).toEqual({ ...state, q: "walnut" });
  });

  it("drops values it does not know", () => {
    expect(stageStateFrom({ stage: "raw", group: "moon", warehouse: "WH-MAIN", vendor: "x", offset: "-3" })).toEqual({
      q: "",
      stage: null,
      group: null,
      warehouse: null,
      vendor: null,
      offset: 0,
    });
    expect(stageStateFrom({ offset: "73" }).offset).toBe(50);
    expect(stageHref({})).toBe("/operations/inventory/stages");
  });
});

describe("quantities per unit", () => {
  it("never adds sheets and pieces together", () => {
    expect(unitsText({ sheets: "40", pcs: "1250" })).toBe("40 sheets · 1,250 pcs");
    expect(unitsText({})).toBe("0");
    expect(unitsText({ pcs: "0" })).toBe("0");
  });

  it("groups digits the Indian way without turning strings into numbers", () => {
    expect(groupDigits("1234567.5")).toBe("12,34,567.5");
    expect(groupDigits("999")).toBe("999");
    expect(groupDigits("-12000")).toBe("-12,000");
  });
});

describe("stockReportHref", () => {
  it("downloads every stage with no filters", () => {
    expect(stockReportHref({ q: "", stage: null, group: null, warehouse: null })).toBe("/api/v1/inventory/stock-by-stage.csv");
  });

  it("carries the screen's filters in the API's names", () => {
    const warehouse = "0190f0a0-0000-7000-8000-000000000001";
    expect(stockReportHref({ q: " oak ", stage: "finished", group: "vendor", warehouse })).toBe(
      `/api/v1/inventory/stock-by-stage.csv?stage=finished&location_group=vendor&warehouse_id=${warehouse}&q=oak`,
    );
  });
});
