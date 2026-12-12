import { describe, expect, it } from "vitest";
import { samplesHref, samplesKey, samplesStateFrom } from "./list-state";

describe("samplesStateFrom", () => {
  it("reads the in-making stage the old list did not know", () => {
    expect(samplesStateFrom({ status: "in_making", q: " walnut ", offset: "30" })).toEqual({ view: "list", q: " walnut ", status: "in_making", offset: 25 });
  });

  it("drops unknown values and reads the overview view", () => {
    expect(samplesStateFrom({ status: "lost", offset: "-1", view: "board" })).toEqual({ view: "list", q: "", status: null, offset: 0 });
    expect(samplesStateFrom({ view: "overview" }).view).toBe("overview");
  });

  it("round-trips through the href", () => {
    const state = { view: "list" as const, q: "oak", status: "dispatched" as const, offset: 25 };
    const url = new URL(samplesHref(state), "http://127.0.0.1");
    expect(samplesStateFrom(Object.fromEntries(url.searchParams))).toEqual(state);
    expect(samplesHref({})).toBe("/sales/samples");
    expect(samplesHref({ view: "overview", status: "requested" })).toBe("/sales/samples?view=overview");
    expect(samplesKey(state)).not.toBe(samplesKey({ ...state, view: "overview" }));
  });
});
