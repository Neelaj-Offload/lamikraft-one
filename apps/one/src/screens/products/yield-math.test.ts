import { describe, expect, it } from "vitest";
import {
  addDec,
  calculateBody,
  costPerPiece,
  divDec,
  floorDiv,
  mulDec,
  pieceLabel,
  requestQuantity,
  sheetYield,
  subDec,
  upperBound,
  yieldProblem,
  type YieldInput,
} from "./yield-math";

const SHEET: YieldInput = {
  sheetLength: "2440",
  sheetWidth: "1220",
  pieceLength: "450",
  pieceWidth: "300",
  sideGap: "5",
  middleGap: "6",
  rotate: true,
};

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

describe("upperBound", () => {
  it("bounds the pieces of a sheet by area with half a gap round each piece", () => {
    // usable 2430 × 1210, grown by the 6 mm gap: 2436 × 1216; piece 456 × 306
    expect(upperBound(SHEET)).toBe(Math.floor((2436 * 1216) / (456 * 306)));
  });

  it("is zero when the piece cannot fit either way", () => {
    expect(upperBound({ ...SHEET, pieceLength: "3000" })).toBe(0);
  });

  it("counts a piece that only fits turned when turning is allowed", () => {
    const tall = { ...SHEET, pieceLength: "1000", pieceWidth: "1300" };
    expect(upperBound(tall)).toBeGreaterThan(0);
    expect(upperBound({ ...tall, rotate: false })).toBe(0);
  });
});

describe("yieldProblem", () => {
  it("accepts a complete input", () => {
    expect(yieldProblem(SHEET)).toBeNull();
  });

  it("names what is missing or impossible", () => {
    expect(yieldProblem({ ...SHEET, sheetLength: "" })).toBe("sheet_missing");
    expect(yieldProblem({ ...SHEET, pieceWidth: "0" })).toBe("piece_missing");
    expect(yieldProblem({ ...SHEET, middleGap: "" })).toBe("gap_missing");
    expect(yieldProblem({ ...SHEET, sideGap: "700" })).toBe("gaps_too_wide");
    expect(yieldProblem({ ...SHEET, pieceLength: "5000" })).toBe("piece_too_large");
  });
});

describe("requestQuantity", () => {
  it("asks for the area bound under the limit", () => {
    expect(requestQuantity(SHEET, 300)).toEqual({ quantity: upperBound(SHEET), capped: false });
  });

  it("caps small pieces at the engine's limit", () => {
    expect(requestQuantity({ ...SHEET, pieceLength: "40", pieceWidth: "40" }, 300)).toEqual({ quantity: 300, capped: true });
  });
});

describe("calculateBody", () => {
  it("maps side gap to margin and middle gap to the saw gap, with no oversize or extras", () => {
    const body = calculateBody(SHEET, 20);
    expect(body.settings).toEqual({
      board_length_mm: "2440",
      board_width_mm: "1220",
      margin_mm: "5",
      gap_mm: "6",
      oversize_enabled: false,
      overproduction_enabled: false,
    });
    expect(body.items[0]).toMatchObject({ length_mm: "450", width_mm: "300", quantity: 20, grain_rule: "free", decor: "YIELD", sku: "450 × 300" });
  });

  it("locks the grain when pieces may not turn", () => {
    expect(calculateBody({ ...SHEET, rotate: false }, 5).items[0]).toMatchObject({ grain_rule: "locked", decor: null });
  });
});

describe("sheetYield", () => {
  const board = (pieces: number, placed: string) => ({
    raw_length_mm: "2440",
    raw_width_mm: "1220",
    placed_area_mm2: placed,
    placements: Array.from({ length: pieces }, (_, index) => index),
  });

  it("reads the fullest sheet and its used and waste share of the whole sheet", () => {
    const result = sheetYield([board(18, "2430000"), board(20, "2700000"), board(3, "405000")]);
    expect(result?.pieces).toBe(20);
    // 2 700 000 / 2 976 800 = 90.70…%
    expect(result?.usedPct).toBe("90.7");
    expect(result?.wastePct).toBe("9.3");
  });

  it("is null when nothing fitted", () => {
    expect(sheetYield([board(0, "0")])).toBeNull();
    expect(sheetYield([])).toBeNull();
  });
});

describe("costPerPiece and pieceLabel", () => {
  it("shares the sheet cost over the pieces, to two places", () => {
    expect(costPerPiece("2500", 20)).toBe("125");
    expect(costPerPiece("1000", 3)).toBe("333.33");
    expect(costPerPiece("", 20)).toBeNull();
    expect(costPerPiece("1000", 0)).toBeNull();
  });

  it("names a piece by its size", () => {
    expect(pieceLabel({ pieceLength: "450.0", pieceWidth: "300" })).toBe("450 × 300");
  });
});
