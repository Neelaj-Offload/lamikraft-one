import { describe, expect, it } from "vitest";
import { customerListHref, customerListKey, customerListQuery, customerListStateFrom } from "./list-state";

describe("customer list market", () => {
  it("reads and writes the market next to the old filters", () => {
    const state = customerListStateFrom({ status: "active", market: "export", country_code: "de" });
    expect(state.market).toBe("export");
    expect(state.country_code).toBe("DE");
    const url = new URL(customerListHref(state), "http://127.0.0.1");
    expect(url.searchParams.get("market")).toBe("export");
    expect(url.searchParams.get("status")).toBe("active");
    expect(customerListStateFrom(Object.fromEntries(url.searchParams))).toEqual(state);
  });

  it("drops an unknown market and keeps the plain URL", () => {
    const state = customerListStateFrom({ market: "abroad" });
    expect(state.market).toBeNull();
    expect(customerListHref(state)).toBe("/sales/parties");
    expect(customerListHref({ market: "domestic" })).toBe("/sales/parties?market=domestic");
  });

  it("sends the market and keys the list on it", () => {
    const state = customerListStateFrom({ status: "active", market: "domestic" });
    expect(customerListQuery(state).market).toBe("domestic");
    expect(customerListQuery({ ...state, market: null }).market).toBeUndefined();
    expect(customerListKey(state)).not.toBe(customerListKey({ ...state, market: null }));
  });
});
