import { describe, expect, it } from "vitest";
import { payablesHref, payablesStateFrom, poEntityListHref, poEntityStateFrom } from "./list-state";

const VENDOR = "0192f3a4-5b6c-7d8e-9f01-23456789abcd";

describe("purchase order entity tabs", () => {
  it("keeps the shared filters and adds the entity", () => {
    const state = poEntityStateFrom({ q: "kaveri", status: "issued", overdue: "1", offset: "25", entity: "PANELART" });
    expect(state).toEqual({ q: "kaveri", status: "issued", overdue: true, offset: 25, entity: "PANELART" });
    const url = new URL(poEntityListHref(state), "http://127.0.0.1");
    expect(poEntityStateFrom(Object.fromEntries(url.searchParams))).toEqual(state);
  });

  it("drops a malformed entity and links All without it", () => {
    expect(poEntityStateFrom({ entity: "crown; drop" }).entity).toBeNull();
    expect(poEntityListHref({ q: "", status: null, overdue: false, offset: 0, entity: null })).toBe("/operations/purchasing/orders");
    expect(poEntityListHref({ q: "", status: null, overdue: false, offset: 0, entity: "CROWN" })).toBe("/operations/purchasing/orders?entity=CROWN");
  });
});

describe("payables state", () => {
  it("parses and round-trips", () => {
    const state = payablesStateFrom({ step: "part_paid", entity: "CROWN", vendor: VENDOR, offset: "50" });
    expect(state).toEqual({ step: "part_paid", entity: "CROWN", vendor: VENDOR, offset: 50 });
    const url = new URL(payablesHref(state), "http://127.0.0.1");
    expect(payablesStateFrom(Object.fromEntries(url.searchParams))).toEqual(state);
  });

  it("defaults to bills to pay and ignores unknown values", () => {
    expect(payablesStateFrom({ step: "everything", vendor: "not-a-uuid", offset: "x" })).toEqual({ step: "to_pay", entity: null, vendor: null, offset: 0 });
    expect(payablesHref({ step: "to_pay" })).toBe("/operations/purchasing/payables");
  });
});
