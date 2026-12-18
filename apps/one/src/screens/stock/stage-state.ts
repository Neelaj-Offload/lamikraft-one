/** URL <-> the stock-by-stage view. Plain module: the server page parses with it, the client screen builds links. */

import { LOCATION_GROUPS, STAGE_PAGE_SIZE, STAGES, type LocationGroup, type Stage } from "~/data/stock-stages";

export interface StageState {
  q: string;
  stage: Stage | null;
  group: LocationGroup | null;
  warehouse: string | null;
  /** The vendor picked in the boards panel. */
  vendor: string | null;
  offset: number;
}

type Search = Record<string, string | string[] | undefined>;
const first = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const uuidOrNull = (v: string | undefined) => (v && UUID.test(v) ? v : null);

export const STAGE_ROUTE = "/operations/inventory/stages";

export function stageStateFrom(search: Search): StageState {
  const rawOffset = Number.parseInt(first(search.offset) ?? "0", 10);
  return {
    q: (first(search.q) ?? "").slice(0, 200),
    stage: STAGES.find((s) => s === first(search.stage)) ?? null,
    group: LOCATION_GROUPS.find((g) => g === first(search.group)) ?? null,
    warehouse: uuidOrNull(first(search.warehouse)),
    vendor: uuidOrNull(first(search.vendor)),
    offset: Number.isFinite(rawOffset) && rawOffset > 0 ? rawOffset - (rawOffset % STAGE_PAGE_SIZE) : 0,
  };
}

export function stageHref(state: Partial<StageState>): string {
  const query = new URLSearchParams();
  if (state.q?.trim()) query.set("q", state.q.trim());
  if (state.stage) query.set("stage", state.stage);
  if (state.group) query.set("group", state.group);
  if (state.warehouse) query.set("warehouse", state.warehouse);
  if (state.vendor) query.set("vendor", state.vendor);
  if (state.offset) query.set("offset", String(state.offset));
  const s = query.toString();
  return s ? `${STAGE_ROUTE}?${s}` : STAGE_ROUTE;
}

/** The stock report download for the same filters as the screen (`GET /inventory/stock-by-stage.csv`; no paging). */
export function stockReportHref(state: Pick<StageState, "q" | "stage" | "group" | "warehouse">): string {
  const query = new URLSearchParams();
  if (state.stage) query.set("stage", state.stage);
  if (state.group) query.set("location_group", state.group);
  if (state.warehouse) query.set("warehouse_id", state.warehouse);
  if (state.q.trim()) query.set("q", state.q.trim());
  const s = query.toString();
  return `/api/v1/inventory/stock-by-stage.csv${s ? `?${s}` : ""}`;
}

/** "40 sheets · 1,250 pcs": a quantity per unit, never added across units. */
export function unitsText(byUnit: Record<string, string> | undefined): string {
  const entries = Object.entries(byUnit ?? {}).filter(([, value]) => value !== "0");
  if (entries.length === 0) return "0";
  return entries.map(([unit, value]) => `${groupDigits(value)} ${unit}`).join(" · ");
}

/** Thousands separators on a decimal string without turning it into a number (en-IN grouping). */
export function groupDigits(value: string): string {
  const negative = value.startsWith("-");
  const [whole = "0", fraction] = (negative ? value.slice(1) : value).split(".");
  const last3 = whole.slice(-3);
  const rest = whole.slice(0, -3);
  const grouped = rest ? `${rest.replace(/\B(?=(\d{2})+(?!\d))/g, ",")},${last3}` : last3;
  return `${negative ? "-" : ""}${grouped}${fraction ? `.${fraction}` : ""}`;
}
