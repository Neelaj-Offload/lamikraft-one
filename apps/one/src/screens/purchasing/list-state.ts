/**
 * URL state of the purchase-order list's entity tabs and of the payables screen. A plain module: server pages parse
 * their search params with it, client screens build links. The order list keeps the shared helpers' parameters
 * (q, status, overdue, offset) and adds `entity`; unknown values fall back to the defaults.
 */

import { poListHref, poStateFrom, type PoListState } from "@/features/procurement/list-state";

type Params = Record<string, string | string[] | undefined>;
const one = (params: Params, key: string): string | undefined => {
  const value = params[key];
  return Array.isArray(value) ? value[0] : value;
};

const ENTITY = /^[A-Z][A-Z0-9_]{1,19}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const entityOf = (params: Params) => {
  const raw = one(params, "entity");
  return raw && ENTITY.test(raw) ? raw : null;
};

export interface PoEntityListState extends PoListState {
  /** a billing entity code, or null for All */
  entity: string | null;
}

export function poEntityStateFrom(params: Params): PoEntityListState {
  return { ...poStateFrom(params), entity: entityOf(params) };
}

export function poEntityListHref(state: PoEntityListState): string {
  const base = poListHref(state);
  if (!state.entity) return base;
  return `${base}${base.includes("?") ? "&" : "?"}entity=${encodeURIComponent(state.entity)}`;
}

export const PAYABLE_STEP_VALUES = ["to_approve", "to_pay", "part_paid", "paid", "advances"] as const;
export type PayableStepValue = (typeof PAYABLE_STEP_VALUES)[number];

export interface PayablesState {
  step: PayableStepValue;
  entity: string | null;
  vendor: string | null;
  offset: number;
}

export function payablesStateFrom(params: Params): PayablesState {
  const step = PAYABLE_STEP_VALUES.find((value) => value === one(params, "step")) ?? "to_pay";
  const vendor = one(params, "vendor");
  const offset = one(params, "offset") ?? "";
  return {
    step,
    entity: entityOf(params),
    vendor: vendor && UUID.test(vendor) ? vendor.toLowerCase() : null,
    offset: /^\d{1,7}$/.test(offset) ? Number.parseInt(offset, 10) : 0,
  };
}

export function payablesHref(state: Partial<PayablesState>): string {
  const search = new URLSearchParams();
  if (state.step && state.step !== "to_pay") search.set("step", state.step);
  if (state.entity) search.set("entity", state.entity);
  if (state.vendor) search.set("vendor", state.vendor);
  if (state.offset) search.set("offset", String(state.offset));
  const text = search.toString();
  return text ? `/operations/purchasing/payables?${text}` : "/operations/purchasing/payables";
}
