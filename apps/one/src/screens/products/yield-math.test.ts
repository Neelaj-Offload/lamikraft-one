import { describe, expect, it } from "vitest";
import { addDec, cutListCost, divDec, floorDiv, mulDec, subDec, type CostedItem } from "./yield-math";

describe("decimal arithmetic", () => {
  it("adds, subtracts and multiplies exactly", () => {
    expect(addDec("0.1", "0.2")).toBe("0.3");
    expect(subDec("100", "86.43")).toBe("13.57");
    expect(subDec("5", "7.5")).toBe("-2.5");
    expect(mulDec("2440", "1220")).toBe("2976800");
    expect(mulDec("1.5", "0.25")).toBe("0.375");
  });

  it("divides with half-up rounding", () => {
    expect(divDec("1000", "3", 2)).toBe("333.33");
    expect(divDec("2", "3", 2)).toBe("0.67");
    expect(divDec("0.125", "1", 2)).toBe("0.13");
    expect(divDec("10", "4", 0)).toBe("3");
    expect(() => divDec("1", "0", 2)).toThrow(RangeError);
  });

  it("floors a division to a whole number", () => {
    expect(floorDiv("2976800", "135000")).toBe(22);
    expect(floorDiv("10", "20")).toBe(0);
  });
});

describe("cutListCost", () => {
  const tray: CostedItem = { line_no: 1, sku: "TRAY", length_mm: "600", width_mm: "400", produced: 4 };
  const coaster: CostedItem = { line_no: 2, sku: "COASTER", length_mm: "100", width_mm: "100", produced: 24 };

  it("prices the standard sheets and shares the total by area", () => {
    // 2 sheets at 2,400 = 4,800. Area made: 4 x 240,000 + 24 x 10,000 = 1,200,000 mm²
    const cost = cutListCost("2400", 2, [tray, coaster]);
    expect(cost?.total).toBe("4800");
    expect(cost?.perPiece).toEqual([
      { line_no: 1, sku: "TRAY", each: "960" }, // 4,800 x 240,000 / 1,200,000
      { line_no: 2, sku: "COASTER", each: "40" }, // 4,800 x 10,000 / 1,200,000
    ]);
    // the shares add back up to the total
    expect(addDec(mulDec("960", "4"), mulDec("40", "24"))).toBe("4800");
  });

  it("rounds each share to two places", () => {
    const cost = cutListCost("1000", 1, [{ ...coaster, produced: 3 }]);
    expect(cost?.perPiece[0]?.each).toBe("333.33");
  });

  it("leaves out rows that produced nothing", () => {
    const cost = cutListCost("2400", 1, [tray, { ...coaster, produced: 0 }]);
    expect(cost?.perPiece.map((row) => row.sku)).toEqual(["TRAY"]);
    expect(cost?.perPiece[0]?.each).toBe("600");
  });

  it("is null without a cost, a sheet or a piece", () => {
    expect(cutListCost("", 2, [tray])).toBeNull();
    expect(cutListCost("0", 2, [tray])).toBeNull();
    expect(cutListCost("2400", 0, [tray])).toBeNull();
    expect(cutListCost("2400", 1, [{ ...tray, produced: 0 }])).toBeNull();
  });
});
