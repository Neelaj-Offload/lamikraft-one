import { describe, expect, it } from "vitest";
import { entitiesFrom } from "./billing-entities";

describe("entitiesFrom", () => {
  it("reads code, name and the default in order", () => {
    const value = {
      entities: [
        { code: "CROWN", name: "Crown", legal_name: "Crown Decor Pvt. Ltd.", is_default: true },
        { code: "PANELART", name: "Panel Art", legal_name: "Panel Art" },
      ],
    };
    expect(entitiesFrom(value)).toEqual([
      { code: "CROWN", name: "Crown", isDefault: true },
      { code: "PANELART", name: "Panel Art", isDefault: false },
    ]);
  });

  it("skips malformed items and anything that is not a setting value", () => {
    expect(entitiesFrom({ entities: [{ code: 1, name: "x" }, null, { code: "OK", name: "Fine" }] })).toEqual([{ code: "OK", name: "Fine", isDefault: false }]);
    expect(entitiesFrom(null)).toEqual([]);
    expect(entitiesFrom({ entities: "nope" })).toEqual([]);
  });
});
