import { describe, expect, it } from "vitest";
import type { ChallanDetail } from "@/features/challans/types";
import { bringBackBody, conversionLines, EMPTY_EXHIBITION, exhibitionBody, exhibitionProblems, purposeFrom, withPurpose } from "./challans";

const WH = "0190d3a0-0000-7000-8000-000000000001";

describe("exhibition challans (December 2026, L3)", () => {
  it("asks for the exhibition and the warehouse, and keeps the dates in order", () => {
    expect(exhibitionProblems(EMPTY_EXHIBITION)).toEqual({
      exhibition_name: expect.any(String),
      warehouse_id: expect.any(String),
    });
    expect(exhibitionProblems({ ...EMPTY_EXHIBITION, exhibition_name: "Fair", warehouse_id: WH, starts_on: "2026-10-20", ends_on: "2026-10-19" })).toEqual({
      ends_on: expect.any(String),
    });
  });

  it("builds a returnable transfer into the warehouse's exhibition stock, due back when it ends", () => {
    const body = exhibitionBody({ ...EMPTY_EXHIBITION, exhibition_name: "  India Design Week ", warehouse_id: WH, starts_on: "2026-10-20", ends_on: "2026-10-25" });
    expect(body).toEqual({
      challan_type: "transfer",
      return_type: "returnable",
      destination_type: "warehouse",
      purpose: "exhibition",
      exhibition_name: "India Design Week",
      destination_warehouse_id: WH,
      exhibition_starts_on: "2026-10-20",
      exhibition_ends_on: "2026-10-25",
      expected_return_date: "2026-10-25",
    });
  });

  it("brings back only what is still out", () => {
    const line = (id: string, outstanding: string, product: string | null = "p1") =>
      ({ id, product_id: product, outstanding_quantity: outstanding, unit: "pcs" }) as ChallanDetail["lines"][number];
    const challan = {
      id: "c1",
      destination_party: "India Design Week",
      exhibition_name: "India Design Week",
      lines: [line("l1", "5"), line("l2", "0"), line("l3", "2", null)],
    } as unknown as ChallanDetail;
    expect(bringBackBody(challan)).toMatchObject({
      challan_type: "return",
      destination_type: "warehouse",
      original_challan_id: "c1",
      lines: [{ line_type: "catalog", product_id: "p1", quantity: "5", unit: "pcs", original_line_id: "l1" }],
    });
    expect(bringBackBody({ ...challan, lines: [line("l2", "0")] } as ChallanDetail)).toBeNull();
  });

  it("keeps the purpose filter in list links", () => {
    expect(purposeFrom("exhibition")).toBe("exhibition");
    expect(purposeFrom(["fair"])).toBeNull();
    expect(withPurpose("/operations/challans", "exhibition")).toBe("/operations/challans?purpose=exhibition");
    expect(withPurpose("/operations/challans?status=issued", "exhibition")).toBe("/operations/challans?status=issued&purpose=exhibition");
    expect(withPurpose("/operations/challans", null)).toBe("/operations/challans");
  });
});

describe("job-work conversions", () => {
  it("sends only lines with a positive quantity", () => {
    expect(conversionLines({ a: "4", b: "", c: "0", d: " 1.5 ", e: "x" })).toEqual([
      { line_id: "a", quantity: "4" },
      { line_id: "d", quantity: "1.5" },
    ]);
  });
});
