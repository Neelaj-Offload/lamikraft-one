/**
 * Marketplaces (module 5, backend/app/modules/marketplaces):
 * - GET   /api/v1/marketplaces/setup                          active warehouse? live credentials set per platform (booleans)
 * - GET   /api/v1/marketplaces/channels                       the four channels (Demo or Live)
 * - GET   /api/v1/marketplaces/channels/{id}                  listings and recent orders
 * - PATCH /api/v1/marketplaces/channels/{id}                  mode, warehouse, on/off
 * - POST  /api/v1/marketplaces/channels/{id}/listings         map a channel SKU to a product
 * - PATCH /api/v1/marketplaces/listings/{id}                  push on/off, product type, ASIN / FSN (external_id)
 * - POST  /api/v1/marketplaces/channels/{id}/simulate-order   Demo: an order arrives
 * - POST  /api/v1/marketplaces/channels/{id}/sync             fetch orders, push free stock (low-stock rules apply)
 * Settlement reports (December scope L2):
 * - GET   /api/v1/marketplaces/channels/{id}/settlements      the channel's imported reports
 * - POST  /api/v1/marketplaces/channels/{id}/settlements      import a file stored with POST /api/v1/files?purpose=import
 * - POST  /api/v1/marketplaces/channels/{id}/settlements/fetch  Live Amazon: pull new settlement reports (each once)
 * - GET   /api/v1/marketplaces/settlements/{id}               totals, headings, unmapped SKUs
 * - GET   /api/v1/marketplaces/settlements/{id}/by-product    units, gross, deductions by heading, net per product
 * - GET   /api/v1/marketplaces/settlements/template.csv       the generic template (Pepperfry, the website)
 */

import { useQuery } from "@tanstack/react-query";
import { api, requestUntyped, type ApiClient } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import type { components } from "@/lib/api/schema";

type S = components["schemas"];
export type Channel = S["ChannelRead"];
export type ChannelDetail = S["ChannelDetail"];
export type Listing = S["ListingRead"];
export type MarketplaceOrder = S["OrderRead"];
export type SyncSummary = S["SyncSummary"];
export type Settlement = S["SettlementRead"];
export type SettlementDetail = S["SettlementDetail"];
export type SettlementReport = S["SettlementReport"];
export type ProductPayout = S["ProductPayout"];
export type StockState = NonNullable<Listing["stock_state"]>;
export type SettlementParser = "amazon" | "flipkart" | "generic";
export type MarketplaceSetup = S["MarketplaceSetup"];
export type SettlementFetchResult = S["SettlementFetchResult"];
export type GstBillCreate = S["GstBillCreate"];
export type GstBillRead = S["GstBillRead"];

const BASE = "/api/v1/marketplaces";
const channelPath = (id: string): `/api/v1/${string}` => `${BASE}/channels/${encodeURIComponent(id)}`;

export const marketplaceKeys = {
  channels: () => ["marketplaces", "channels"] as const,
  setup: () => ["marketplaces", "setup"] as const,
  channel: (id: string) => ["marketplaces", "channel", { id }] as const,
  settlements: (channelId: string) => ["marketplaces", "settlements", { channelId }] as const,
  settlement: (id: string) => ["marketplaces", "settlement", { id }] as const,
  settlementReport: (id: string) => ["marketplaces", "settlement-report", { id }] as const,
};
export const SETTLEMENT_TEMPLATE_URL = `${BASE}/settlements/template.csv`;
export const MARKETPLACE_INVALIDATE = [["marketplaces"] as const, queryKeys.inventory.all(), ["stock-categories"] as const] as const;

export function useChannels() {
  return useQuery({ queryKey: marketplaceKeys.channels(), queryFn: ({ signal }) => requestUntyped<Channel[]>(api, "get", `${BASE}/channels`, { signal }) });
}

/** Fetched only when no channel exists: whether that is because the company has no active warehouse yet. */
export function useMarketplaceSetup(enabled: boolean) {
  return useQuery({
    queryKey: marketplaceKeys.setup(),
    queryFn: ({ signal }) => requestUntyped<MarketplaceSetup>(api, "get", `${BASE}/setup`, { signal }),
    enabled,
  });
}

export function useChannel(id: string) {
  return useQuery({ queryKey: marketplaceKeys.channel(id), queryFn: ({ signal }) => requestUntyped<ChannelDetail>(api, "get", channelPath(id), { signal }) });
}

export function updateChannel(
  id: string,
  body: { expected_version: number; mode?: "demo" | "live"; warehouse_id?: string; is_active?: boolean; flag_below?: string; pause_below?: string },
  client: ApiClient = api,
) {
  return requestUntyped<ChannelDetail>(client, "patch", channelPath(id), { body });
}

export function createListing(
  id: string,
  body: { product_id: string; channel_sku: string; external_id?: string | null; product_type?: string | null; push_stock?: boolean },
  client: ApiClient = api,
) {
  return requestUntyped<ChannelDetail>(client, "post", `${channelPath(id)}/listings`, { body });
}

export function updateListing(
  id: string,
  body: { expected_version: number; push_stock?: boolean; is_active?: boolean; external_id?: string | null; product_type?: string | null },
  client: ApiClient = api,
) {
  return requestUntyped<ChannelDetail>(client, "patch", `${BASE}/listings/${encodeURIComponent(id)}` as `/api/v1/${string}`, { body });
}

export function simulateOrder(id: string, body: { channel_sku: string; quantity: number }, client: ApiClient = api) {
  return requestUntyped<MarketplaceOrder>(client, "post", `${channelPath(id)}/simulate-order`, { body });
}

/** The company's GST bill for a registered buyer of a posted order: a draft invoice in Tally's series (finance only). */
export function raiseGstBill(orderId: string, body: GstBillCreate, client: ApiClient = api) {
  return requestUntyped<GstBillRead>(client, "post", `${BASE}/orders/${encodeURIComponent(orderId)}/gst-bill`, { body });
}

export function syncChannel(id: string, client: ApiClient = api) {
  return requestUntyped<SyncSummary>(client, "post", `${channelPath(id)}/sync`, {});
}

const settlementPath = (id: string): `/api/v1/${string}` => `${BASE}/settlements/${encodeURIComponent(id)}`;

export function useSettlements(channelId: string, enabled = true) {
  return useQuery({
    queryKey: marketplaceKeys.settlements(channelId),
    queryFn: ({ signal }) => requestUntyped<Settlement[]>(api, "get", `${channelPath(channelId)}/settlements`, { signal }),
    enabled,
  });
}

export function useSettlement(id: string | null) {
  return useQuery({
    queryKey: marketplaceKeys.settlement(id ?? ""),
    queryFn: ({ signal }) => requestUntyped<SettlementDetail>(api, "get", settlementPath(id ?? ""), { signal }),
    enabled: id !== null,
  });
}

export function useSettlementReport(id: string | null) {
  return useQuery({
    queryKey: marketplaceKeys.settlementReport(id ?? ""),
    queryFn: ({ signal }) => requestUntyped<SettlementReport>(api, "get", `${settlementPath(id ?? "")}/by-product`, { signal }),
    enabled: id !== null,
  });
}

/** Store the file (purpose import), then import it as the channel's settlement report. */
export async function importSettlement(
  channelId: string,
  file: File,
  options: { parser?: SettlementParser | null; period_from?: string | null; period_to?: string | null } = {},
  client: ApiClient = api,
): Promise<SettlementDetail> {
  const form = new FormData();
  form.append("file", file);
  const stored = await requestUntyped<{ id: string }>(client, "post", "/api/v1/files", { params: { query: { purpose: "import" } }, body: form });
  return requestUntyped<SettlementDetail>(client, "post", `${channelPath(channelId)}/settlements`, {
    body: { file_id: stored.id, parser: options.parser ?? null, period_from: options.period_from || null, period_to: options.period_to || null },
  });
}

/** Live Amazon: list the settlement reports Amazon generated, download the new ones and import each once. */
export function fetchSettlements(channelId: string, client: ApiClient = api) {
  return requestUntyped<SettlementFetchResult>(client, "post", `${channelPath(channelId)}/settlements/fetch`, {});
}
