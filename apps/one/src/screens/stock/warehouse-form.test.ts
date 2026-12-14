import { describe, expect, it } from "vitest";
import { ProblemError } from "@/lib/api/errors";
import {
  countryName,
  createBody,
  emptyForm,
  formOf,
  normaliseCode,
  normaliseCountry,
  serverErrors,
  updateBody,
  validate,
  withMarket,
  type WarehouseValues,
} from "./warehouse-form";

const MAIN: WarehouseValues = {
  code: "WH-MAIN",
  name: "Main Warehouse",
  market: "domestic",
  country_code: "IN",
  address: "Plot 4, Bhiwandi",
  branch_id: "b-ho",
  is_active: true,
};

describe("a new warehouse", () => {
  it("starts domestic, in India, in the branch given", () => {
    expect(emptyForm("b-ho")).toEqual({ code: "", name: "", market: "domestic", country: "IN", address: "", branchId: "b-ho", isActive: true });
  });

  it("needs a code and a name", () => {
    expect(validate(emptyForm(), "create")).toEqual({ code: "Enter a short code, for example WH-NL.", name: "Enter the warehouse name." });
  });

  it("refuses codes the server would refuse", () => {
    expect(validate({ ...emptyForm(), code: "-WH", name: "x" }, "create").code).toMatch(/up to 20 letters/);
    expect(validate({ ...emptyForm(), code: "WH-ROTTERDAM-DROPSHIP1", name: "x" }, "create").code).toMatch(/up to 20 letters/);
    expect(validate({ ...emptyForm(), code: "WH-NL", name: "Rotterdam" }, "create")).toEqual({});
  });

  it("sends trimmed values and nulls for empty optional fields", () => {
    expect(createBody({ ...emptyForm(null), code: " WH-NL ", name: " Rotterdam ", market: "export", country: "NL", address: "  " })).toEqual({
      code: "WH-NL",
      name: "Rotterdam",
      market: "export",
      country_code: "NL",
      address: null,
      branch_id: null,
    });
  });
});

describe("codes and countries", () => {
  it("upper-cases codes and turns spaces into dashes", () => {
    expect(normaliseCode("wh nl")).toBe("WH-NL");
  });

  it("keeps two letters for a country", () => {
    expect(normaliseCountry("nl")).toBe("NL");
    expect(normaliseCountry("u.s.a")).toBe("US");
  });

  it("names the country, or nothing for a code that is not one", () => {
    expect(countryName("NL")).toBe("Netherlands");
    expect(countryName("IN")).toBe("India");
    expect(countryName("ZZ")).toBeNull();
    expect(countryName("QQ")).toBeNull();
    expect(countryName("N")).toBeNull();
    expect(countryName(null)).toBeNull();
  });

  it("needs exactly two letters when a country is given", () => {
    expect(validate({ ...emptyForm(), code: "WH-X", name: "x", country: "N" }, "create").country_code).toMatch(/two-letter/);
    expect(validate({ ...emptyForm(), code: "WH-X", name: "x", country: "" }, "create")).toEqual({});
  });
});

describe("switching market", () => {
  it("fills India for domestic and clears it for export", () => {
    const exportForm = withMarket(emptyForm(), "export");
    expect(exportForm).toMatchObject({ market: "export", country: "" });
    expect(withMarket(exportForm, "domestic")).toMatchObject({ market: "domestic", country: "IN" });
  });

  it("keeps a country the person chose", () => {
    expect(withMarket({ ...emptyForm(), market: "export", country: "NL" }, "domestic")).toMatchObject({ market: "domestic", country: "NL" });
  });
});

describe("editing a warehouse", () => {
  it("does not check the code, which cannot change", () => {
    expect(validate(formOf(MAIN), "edit")).toEqual({});
  });

  it("sends only what changed", () => {
    expect(updateBody(formOf(MAIN), MAIN)).toEqual({});
    expect(updateBody({ ...formOf(MAIN), name: "Main store ", address: "" }, MAIN)).toEqual({ name: "Main store", address: null });
    expect(updateBody({ ...formOf(MAIN), isActive: false }, MAIN)).toEqual({ is_active: false });
    expect(updateBody({ ...formOf(MAIN), market: "export", country: "US" }, MAIN)).toEqual({ market: "export", country_code: "US" });
  });

  it("sets the market of a warehouse that had none", () => {
    const legacy = { ...MAIN, market: null, country_code: null };
    expect(formOf(legacy)).toMatchObject({ market: "domestic", country: "" });
    expect(updateBody(formOf(legacy), legacy)).toEqual({ market: "domestic" });
  });
});

describe("errors from the server", () => {
  it("puts a duplicate code under the Code field", () => {
    const error = new ProblemError({
      title: "Validation failed",
      status: 422,
      code: "validation_failed",
      detail: "A warehouse with this code exists",
      errors: [{ loc: ["body", "code"], msg: "code already used", code: "duplicate_code" }],
    });
    expect(serverErrors(error)).toEqual({ fields: { code: "Another warehouse already has this code." }, message: null });
  });

  it("keeps the server's message for other fields", () => {
    const error = new ProblemError({
      title: "Validation failed",
      status: 422,
      code: "validation_failed",
      errors: [{ loc: ["body", "country_code"], msg: "String should match pattern", code: "string_pattern_mismatch" }],
    });
    expect(serverErrors(error).fields).toEqual({ country_code: "String should match pattern" });
  });

  it("falls back to one line when no field is named", () => {
    const error = new ProblemError({ title: "Forbidden", status: 403, code: "permission_denied", detail: "You may not manage warehouses" });
    expect(serverErrors(error)).toEqual({ fields: {}, message: "You may not manage warehouses" });
    expect(serverErrors(new Error("offline")).message).toBe("The connection dropped. Try again.");
  });
});
