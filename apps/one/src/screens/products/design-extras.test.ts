import { describe, expect, it } from "vitest";
import { applyDesignExtras, emptyExtrasState, hasExtras, outcomeComplete, variantSpecification, type ExtrasApi, type VariantTarget } from "./design-extras";

const TARGETS: VariantTarget[] = [
  { productId: "p1", productKey: "CB07-892-S", size: { label: "Small", length_mm: "300", width_mm: "200" } },
  { productId: "p2", productKey: "CB07-892-M", size: { label: "Medium", length_mm: null, width_mm: null } },
];

class Refused extends Error {
  constructor(
    message: string,
    readonly duplicate = false,
  ) {
    super(message);
  }
}

/** A fake API that records every call and fails where it is told to. */
function fakeApi(fail: { spec?: string[]; store?: string[]; attach?: string[]; duplicate?: string[] } = {}) {
  const calls: string[] = [];
  const api: ExtrasApi<string> = {
    readVersion: async (id) => {
      calls.push(`version ${id}`);
      return 3;
    },
    putSpecification: async (id, version, spec) => {
      calls.push(`spec ${id} v${version} ${JSON.stringify(spec)}`);
      if (fail.spec?.includes(id)) throw new Refused("The thickness is not a length.");
    },
    storePhoto: async (file) => {
      calls.push(`store ${file}`);
      if (fail.store?.includes(file)) throw new Refused("That file is too large.");
      return `file-${file}`;
    },
    attachPhoto: async (id, fileId) => {
      calls.push(`attach ${id} ${fileId}`);
      if (fail.duplicate?.includes(`${id} ${fileId}`)) throw new Refused("Already there", true);
      if (fail.attach?.includes(`${id} ${fileId}`)) throw new Refused("The product is archived.");
    },
    isDuplicate: (error) => error instanceof Refused && error.duplicate,
    describe: (error) => (error instanceof Error ? error.message : "Unknown"),
  };
  return { api, calls };
}

describe("variantSpecification", () => {
  it("adds the product's own size to the shared fields", () => {
    expect(variantSpecification({ thickness_mm: "12", finish: "Matte" }, TARGETS[0]!.size)).toEqual({
      thickness_mm: "12",
      finish: "Matte",
      size_label: "Small",
      length_mm: "300",
      width_mm: "200",
    });
    expect(variantSpecification({}, TARGETS[1]!.size)).toEqual({ size_label: "Medium" });
  });
});

describe("applyDesignExtras", () => {
  it("stores each photo once and puts the specification and every photo on every product", async () => {
    const { api, calls } = fakeApi();
    const progress: number[] = [];
    const extras = { spec: { thickness_mm: "12" }, photos: ["a.jpg", "b.jpg"] };
    const state = await applyDesignExtras(TARGETS, extras, api, emptyExtrasState(2), (done) => progress.push(done));

    expect(calls.filter((call) => call.startsWith("store"))).toEqual(["store a.jpg", "store b.jpg"]);
    expect(calls).toContain('spec p1 v3 {"thickness_mm":"12","size_label":"Small","length_mm":"300","width_mm":"200"}');
    expect(calls).toContain("attach p2 file-b.jpg");
    expect(state.outcomes.p1).toMatchObject({ spec: "saved", attached: [0, 1], photoErrors: [] });
    expect(state.outcomes.p2).toMatchObject({ spec: "saved", attached: [0, 1], photoErrors: [] });
    expect(TARGETS.every((target) => outcomeComplete(state.outcomes[target.productId], extras))).toBe(true);
    expect(progress).toEqual([1, 2]);
  });

  it("reports a failure on the product it happened to, and carries on with the rest", async () => {
    const { api } = fakeApi({ spec: ["p1"], attach: ["p2 file-a.jpg"] });
    const extras = { spec: { thickness_mm: "x" }, photos: ["a.jpg"] };
    const state = await applyDesignExtras(TARGETS, extras, api, emptyExtrasState(1));

    expect(state.outcomes.p1).toMatchObject({ spec: "failed", specError: "The thickness is not a length.", attached: [0] });
    expect(state.outcomes.p2).toMatchObject({ spec: "saved", attached: [], photoErrors: ["Photo 1: The product is archived."] });
    expect(outcomeComplete(state.outcomes.p1, extras)).toBe(false);
    expect(outcomeComplete(state.outcomes.p2, extras)).toBe(false);
  });

  it("marks a photo that could not be stored as failed on every product", async () => {
    const { api, calls } = fakeApi({ store: ["big.jpg"] });
    const state = await applyDesignExtras(TARGETS, { spec: null, photos: ["big.jpg", "ok.jpg"] }, api, emptyExtrasState(2));

    expect(calls.some((call) => call.includes("file-big.jpg"))).toBe(false);
    expect(state.fileIds).toEqual([null, "file-ok.jpg"]);
    expect(state.outcomes.p1).toMatchObject({ spec: "none", attached: [1], photoErrors: ["Photo 1: That file is too large."] });
    expect(state.outcomes.p2?.photoErrors).toHaveLength(1);
  });

  it("on a second run, redoes only what failed and never uploads a stored photo again", async () => {
    const first = fakeApi({ spec: ["p1"], attach: ["p2 file-a.jpg"] });
    const extras = { spec: { finish: "Matte" }, photos: ["a.jpg"] };
    const state = await applyDesignExtras(TARGETS, extras, first.api, emptyExtrasState(1));

    const second = fakeApi({ duplicate: [] });
    const again = await applyDesignExtras(TARGETS, extras, second.api, state);
    expect(second.calls).toEqual([
      "version p1",
      'spec p1 v3 {"finish":"Matte","size_label":"Small","length_mm":"300","width_mm":"200"}',
      "attach p2 file-a.jpg",
    ]);
    expect(TARGETS.every((target) => outcomeComplete(again.outcomes[target.productId], extras))).toBe(true);
  });

  it("counts a photo the product already has as attached", async () => {
    const { api } = fakeApi({ duplicate: ["p1 file-a.jpg"] });
    const state = await applyDesignExtras(TARGETS.slice(0, 1), { spec: null, photos: ["a.jpg"] }, api, emptyExtrasState(1));
    expect(state.outcomes.p1).toMatchObject({ attached: [0], photoErrors: [] });
  });
});

describe("hasExtras and outcomeComplete", () => {
  it("knows when there is nothing to add", () => {
    expect(hasExtras({ spec: null, photos: [] })).toBe(false);
    expect(hasExtras({ spec: {}, photos: [] })).toBe(true);
    expect(outcomeComplete(undefined, { spec: null, photos: [] })).toBe(true);
    expect(outcomeComplete(undefined, { spec: null, photos: ["a"] })).toBe(false);
  });
});
