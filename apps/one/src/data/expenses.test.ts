import { describe, expect, it } from "vitest";
import { claimStatus, firstDay, isMonth, lastDay, monthSpan, pnlRangeFrom, shiftMonth } from "./expenses";

describe("months for the profit and loss", () => {
  it("knows the first and last calendar day of a month", () => {
    expect(firstDay("2026-10")).toBe("2026-10-01");
    expect(lastDay("2026-10")).toBe("2026-10-31");
    expect(lastDay("2026-02")).toBe("2026-02-28");
    expect(lastDay("2028-02")).toBe("2028-02-29");
    expect(lastDay("2026-12")).toBe("2026-12-31");
  });

  it("moves across year ends", () => {
    expect(shiftMonth("2026-03", 5)).toBe("2025-10");
    expect(shiftMonth("2026-12", -1)).toBe("2027-01");
    expect(monthSpan("2025-11", "2026-02")).toBe(4);
    expect(monthSpan("2026-02", "2025-11")).toBe(0);
  });

  it("reads the range from the URL or falls back to the last six months", () => {
    expect(pnlRangeFrom({}, "2026-10")).toEqual({ from: "2026-05", to: "2026-10", currency: null });
    expect(pnlRangeFrom({ from: "2026-04", to: "2026-09", currency: "EUR" }, "2026-10")).toEqual({ from: "2026-04", to: "2026-09", currency: "EUR" });
    // reversed, too long or malformed ranges are not sent to the server
    expect(pnlRangeFrom({ from: "2026-09", to: "2026-04" }, "2026-10")).toEqual({ from: "2025-11", to: "2026-04", currency: null });
    expect(pnlRangeFrom({ from: "2023-01", to: "2026-10" }, "2026-10").from).toBe("2026-05");
    expect(pnlRangeFrom({ from: "2026-13", currency: "eur" }, "2026-10")).toEqual({ from: "2026-05", to: "2026-10", currency: null });
    expect(isMonth("2026-1")).toBe(false);
  });
});

describe("claim status words", () => {
  it("says where a claim stands", () => {
    expect(claimStatus("submitted")).toEqual({ label: "Waiting for approval", tone: "amber" });
    expect(claimStatus("paid").tone).toBe("leaf");
    expect(claimStatus("unknown").label).toBe("unknown");
  });
});
