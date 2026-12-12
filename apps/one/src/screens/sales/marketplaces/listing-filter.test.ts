import { describe, expect, it } from "vitest";
import { filterListings, stockStateCounts } from "./listing-filter";

const rows = [
  { id: "a", stock_state: "ok" as const },
  { id: "b", stock_state: "low_stock" as const },
  { id: "c", stock_state: "paused_low_stock" as const },
  { id: "d", stock_state: null },
];

describe("channel stock filter", () => {
  it("filters by the state of the last push", () => {
    expect(filterListings(rows, "all").map((r) => r.id)).toEqual(["a", "b", "c", "d"]);
    expect(filterListings(rows, "low_stock").map((r) => r.id)).toEqual(["b"]);
    expect(filterListings(rows, "paused_low_stock").map((r) => r.id)).toEqual(["c"]);
  });

  it("counts each state; never-pushed listings only under All", () => {
    expect(stockStateCounts(rows)).toEqual({ all: 4, ok: 1, low_stock: 1, paused_low_stock: 1 });
    expect(stockStateCounts([])).toEqual({ all: 0, ok: 0, low_stock: 0, paused_low_stock: 0 });
  });
});
