import { describe, expect, it } from "vitest";
import { marginTone, monthOptions, patternProblems, samplePattern, tallyHref } from "./tally-export";

describe("monthOptions", () => {
  it("lists the current month first with first and last days, across a year boundary", () => {
    const months = monthOptions("2026-02-14", 3);
    expect(months.map((m) => m.value)).toEqual(["2026-02", "2026-01", "2025-12"]);
    expect(months[0]).toMatchObject({ label: "February 2026", from: "2026-02-01", to: "2026-02-28" });
    expect(months[2]).toMatchObject({ from: "2025-12-01", to: "2025-12-31" });
    expect(monthOptions("2028-02-01", 1)[0]?.to).toBe("2028-02-29");
  });

  it("returns nothing for a malformed date", () => {
    expect(monthOptions("")).toEqual([]);
  });
});

describe("tallyHref", () => {
  it("builds the CSV link with the period and the registered filter", () => {
    expect(tallyHref("2026-10-01", "2026-10-31", true)).toBe("/api/v1/finance/tally/sales-vouchers.csv?from=2026-10-01&to=2026-10-31&registered_only=true");
  });
});

describe("patternProblems", () => {
  it("accepts the default and Tally-like series", () => {
    expect(patternProblems("INV-{fy}-{seq:04}", "financial_year")).toEqual([]);
    expect(patternProblems("CD/{fy_short}/{seq:03}", "financial_year")).toEqual([]);
    expect(patternProblems("LK{seq}", "never")).toEqual([]);
  });

  it("refuses what the server refuses", () => {
    expect(patternProblems("LK{seq}", "financial_year")).toHaveLength(1);
    expect(patternProblems("LK-{fy}", "financial_year")).toHaveLength(1);
    expect(patternProblems("LK-{fy}-{seq}", "never")).toHaveLength(1);
    expect(patternProblems("LK {fy} {seq}", "financial_year")[0]).toMatch(/Character 3/);
    expect(patternProblems("LK-{brand}-{fy}-{seq}", "financial_year")).toHaveLength(1);
    expect(patternProblems("ABCDEFGHIJKLMNOPQRSTUVWXYZ-{fy}-{seq:04}", "financial_year")).toEqual(["A number from this pattern can be longer than 30 characters."]);
  });
});

describe("samplePattern", () => {
  it("renders the next number", () => {
    expect(samplePattern("CD/{fy_short}/{seq:03}", 41, "2026-27")).toBe("CD/26-27/041");
    expect(samplePattern("INV-{fy}-{seq:04}", 7, "2026-27")).toBe("INV-2026-27-0007");
    expect(samplePattern("X{seq}", 12, "all")).toBe("X0012");
  });
});

describe("marginTone", () => {
  it("is red below zero, amber below the threshold, green above, neutral when unknown", () => {
    expect(marginTone("-2.5")).toBe("ember");
    expect(marginTone("6.79")).toBe("amber");
    expect(marginTone("25.00")).toBe("leaf");
    expect(marginTone(null)).toBe("neutral");
  });
});
