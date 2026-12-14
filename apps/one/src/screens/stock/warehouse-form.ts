/**
 * The warehouse form (pure, tested): what the Add and Edit dialogs hold, the checks made before sending, the request
 * bodies for POST and PATCH /api/v1/inventory/warehouses, and where a 422 from the server lands.
 * The rules mirror `WarehouseCreate` / `WarehouseUpdate` in backend/app/modules/inventory/schemas.py.
 */

import { ProblemError } from "@/lib/api/errors";

export type Market = "domestic" | "export";

export const MARKET_LABEL: Readonly<Record<Market, string>> = { domestic: "Domestic", export: "Export" };

export interface WarehouseForm {
  code: string;
  name: string;
  market: Market;
  /** ISO 3166 two-letter code, upper case; empty for none. */
  country: string;
  address: string;
  /** The branch the warehouse belongs to; null for none. */
  branchId: string | null;
  isActive: boolean;
}

/** The fields a warehouse already has, as the API reads them. */
export interface WarehouseValues {
  code: string;
  name: string;
  market?: Market | null;
  country_code?: string | null;
  address: string | null;
  branch_id: string | null;
  is_active: boolean;
}

export type WarehouseField = "code" | "name" | "market" | "country_code" | "address" | "branch_id" | "is_active";
export type WarehouseErrors = Partial<Record<WarehouseField, string>>;

const CODE = /^[A-Z0-9][A-Z0-9-]{0,19}$/;
const COUNTRY = /^[A-Z]{2}$/;
export const NAME_MAX = 200;
export const ADDRESS_MAX = 1000;
export const CODE_MAX = 20;

/** A new warehouse: domestic, in India, in the first branch offered (head office comes first). */
export function emptyForm(branchId: string | null = null): WarehouseForm {
  return { code: "", name: "", market: "domestic", country: "IN", address: "", branchId, isActive: true };
}

/** The Edit dialog's starting values. */
export function formOf(warehouse: WarehouseValues): WarehouseForm {
  return {
    code: warehouse.code,
    name: warehouse.name,
    market: warehouse.market ?? "domestic",
    country: warehouse.country_code ?? "",
    address: warehouse.address ?? "",
    branchId: warehouse.branch_id,
    isActive: warehouse.is_active,
  };
}

/** Codes are stored upper case (the server does the same); spaces are not allowed, so typed ones become dashes. */
export function normaliseCode(input: string): string {
  return input.toUpperCase().replace(/\s+/g, "-");
}

export function normaliseCountry(input: string): string {
  return input.replace(/[^a-zA-Z]/g, "").toUpperCase().slice(0, 2);
}

/**
 * Switching market: domestic stock is in India, so an empty country becomes IN; switching to export clears IN
 * (an export warehouse is somewhere else) and keeps any other country.
 */
export function withMarket(form: WarehouseForm, market: Market): WarehouseForm {
  if (market === form.market) return form;
  if (market === "domestic" && form.country === "") return { ...form, market, country: "IN" };
  if (market === "export" && form.country === "IN") return { ...form, market, country: "" };
  return { ...form, market };
}

let regionNames: Intl.DisplayNames | null | undefined;

/** The country's English name for an ISO-2 code ("NL" → "Netherlands"), or null when the code names no country. */
export function countryName(code: string | null | undefined): string | null {
  if (!code || !COUNTRY.test(code)) return null;
  if (regionNames === undefined) {
    try {
      regionNames = new Intl.DisplayNames(["en"], { type: "region", fallback: "none" });
    } catch {
      regionNames = null;
    }
  }
  const name = regionNames?.of(code);
  // "ZZ" is CLDR's unknown region; anything else unnamed is no country this browser knows
  return name && name !== code && code !== "ZZ" ? name : null;
}

/** Checks made before sending, so the common mistakes are caught without a round trip. */
export function validate(form: WarehouseForm, mode: "create" | "edit"): WarehouseErrors {
  const errors: WarehouseErrors = {};
  if (mode === "create") {
    const code = form.code.trim();
    if (!code) errors.code = "Enter a short code, for example WH-NL.";
    else if (!CODE.test(code)) errors.code = "Use up to 20 letters, digits and dashes, starting with a letter or digit.";
  }
  if (!form.name.trim()) errors.name = "Enter the warehouse name.";
  else if (form.name.trim().length > NAME_MAX) errors.name = `Keep the name under ${NAME_MAX} characters.`;
  if (form.country && !COUNTRY.test(form.country)) errors.country_code = "Use the two-letter country code, for example IN, NL or US.";
  if (form.address.trim().length > ADDRESS_MAX) errors.address = `Keep the address under ${ADDRESS_MAX} characters.`;
  return errors;
}

export interface CreateBody {
  code: string;
  name: string;
  market: Market;
  country_code: string | null;
  address: string | null;
  branch_id: string | null;
}

export function createBody(form: WarehouseForm): CreateBody {
  return {
    code: form.code.trim(),
    name: form.name.trim(),
    market: form.market,
    country_code: form.country || null,
    address: form.address.trim() || null,
    branch_id: form.branchId,
  };
}

export interface UpdateBody {
  name?: string;
  market?: Market;
  country_code?: string | null;
  address?: string | null;
  is_active?: boolean;
}

/** Only what changed, so a PATCH never rewrites a field the person did not touch. Empty when nothing changed. */
export function updateBody(form: WarehouseForm, before: WarehouseValues): UpdateBody {
  const body: UpdateBody = {};
  const name = form.name.trim();
  if (name !== before.name) body.name = name;
  if (form.market !== (before.market ?? null)) body.market = form.market;
  const country = form.country || null;
  if (country !== (before.country_code ?? null)) body.country_code = country;
  const address = form.address.trim() || null;
  if (address !== (before.address ?? null)) body.address = address;
  if (form.isActive !== before.is_active) body.is_active = form.isActive;
  return body;
}

const FIELDS: ReadonlySet<string> = new Set<WarehouseField>(["code", "name", "market", "country_code", "address", "branch_id", "is_active"]);

/**
 * A 422 from the server, split into messages for the form's own fields and one line for everything else
 * (a duplicate code arrives as `["body", "code"]` and lands under the Code field).
 */
export function serverErrors(error: unknown): { fields: WarehouseErrors; message: string | null } {
  if (!(error instanceof ProblemError)) return { fields: {}, message: "The connection dropped. Try again." };
  const fields: WarehouseErrors = {};
  for (const issue of error.validationIssues) {
    const path = issue.loc.filter((part, index) => !(index === 0 && part === "body"));
    const field = String(path[0] ?? "");
    if (FIELDS.has(field) && !fields[field as WarehouseField]) {
      fields[field as WarehouseField] = issue.code === "duplicate_code" ? "Another warehouse already has this code." : issue.msg;
    }
  }
  if (Object.keys(fields).length > 0) return { fields, message: null };
  return { fields, message: error.detail ?? error.title };
}
