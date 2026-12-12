/**
 * Stock by stage and boards at a vendor (December 2026 scope, L3; docs/superpowers/specs/2026-12-12-december-scope-design.md):
 * - GET /api/v1/inventory/stock-by-stage   per product and location: board, WIP or finished, by location group, plus
 *                                          the factory's open orders (on order) and per-stage totals per unit
 * - GET /api/v1/inventory/vendor-boards    per vendor: boards sent, converted, returned and still there (from the ledger)
 * - POST /api/v1/challans/challans/{id}/conversions  record job-work boards as converted against a receipt
 */

import { useQuery } from "@tanstack/react-query";
import { api, idempotencyHeaders, requestUntyped, type ApiClient } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import type { components } from "@/lib/api/schema";

type S = components["schemas"];
export type StageRow = S["StageRow"];
export type StageOnOrder = S["StageOnOrder"];
export type StageTotal = S["StageTotal"];
export type StockByStage = S["StockByStage"];
export type VendorBoards = S["VendorBoards"];
export type VendorBoardRow = S["VendorBoardRow"];
export type VendorBoardsReport = S["VendorBoardsReport"];
export type Stage = StageRow["stage"];
export type LocationGroup = StageRow["location_group"];

export const STAGES: readonly Stage[] = ["board", "wip", "finished"];
export const LOCATION_GROUPS: readonly LocationGroup[] = ["warehouse", "office", "vendor", "customer", "in_transit"];
export const STAGE_PAGE_SIZE = 50;
/** Everything a stock movement can change on these screens. */
export const STAGE_INVALIDATE = [queryKeys.inventory.all(), ["stock-stages"] as const, ["vendor-boards"] as const, ["challans"] as const] as const;

export interface StageQuery {
  stage?: Stage | null;
  location_group?: LocationGroup | null;
  warehouse_id?: string | null;
  party_id?: string | null;
  q?: string;
  offset?: number;
}

export function stageParams(q: StageQuery): Record<string, string | number | undefined> {
  return {
    stage: q.stage || undefined,
    location_group: q.location_group || undefined,
    warehouse_id: q.warehouse_id || undefined,
    party_id: q.party_id || undefined,
    q: q.q?.trim() || undefined,
    offset: q.offset ?? 0,
    limit: STAGE_PAGE_SIZE,
  };
}

export function useStockByStage(q: StageQuery) {
  const params = stageParams(q);
  return useQuery({
    queryKey: ["stock-stages", params] as const,
    queryFn: ({ signal }) => requestUntyped<StockByStage>(api, "get", "/api/v1/inventory/stock-by-stage", { params: { query: params }, signal }),
  });
}

/** Boards at every vendor (no party) or at one vendor. */
export function useVendorBoards(partyId: string | null, enabled = true) {
  return useQuery({
    queryKey: ["vendor-boards", partyId ?? "all"] as const,
    queryFn: ({ signal }) =>
      requestUntyped<VendorBoardsReport>(api, "get", "/api/v1/inventory/vendor-boards", {
        params: { query: partyId ? { party_id: partyId } : {} },
        signal,
      }),
    enabled,
  });
}

export interface ConversionBody {
  expected_version: number;
  reference: string;
  note?: string | null;
  lines: { line_id: string; quantity: string }[];
}

/** Record job-work material as converted by the vendor (posts stock: the Idempotency-Key is required). */
export function recordConversion(challanId: string, body: ConversionBody, key: string, client: ApiClient = api): Promise<unknown> {
  return requestUntyped<unknown>(client, "post", `/api/v1/challans/challans/${encodeURIComponent(challanId)}/conversions` as `/api/v1/${string}`, {
    body,
    headers: idempotencyHeaders(key),
  });
}
