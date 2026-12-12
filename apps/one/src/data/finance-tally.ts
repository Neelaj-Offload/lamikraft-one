"use client";

/**
 * Data for December scope L5 in the Finance and Orders screens: the invoice number series
 * (`/finance/invoice-series`) and the order margins for the orders list (`/finance/orders/margins`).
 * The Tally CSV is a plain download link (`tallyHref` in `./tally-export`).
 */

import { useQuery } from "@tanstack/react-query";
import { api, idempotencyHeaders, unwrap } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";

type Schemas = components["schemas"];
export type InvoiceSeries = Schemas["InvoiceSeriesRead"];
export type InvoiceSeriesInput = Schemas["InvoiceSeriesUpdate"];
export type OrderMarginSummary = Schemas["OrderMarginSummary"];

export const invoiceSeriesKey = () => ["finance", "invoice-series"] as const;
export const orderMarginsKey = (ids: readonly string[]) => ["finance", "order-margins", [...ids].sort()] as const;

export function fetchInvoiceSeries(signal?: AbortSignal): Promise<InvoiceSeries> {
  return unwrap(api.GET("/api/v1/finance/invoice-series", { signal }));
}

export function updateInvoiceSeries(body: InvoiceSeriesInput, key: string): Promise<InvoiceSeries> {
  return unwrap(api.PUT("/api/v1/finance/invoice-series", { body, headers: idempotencyHeaders(key) }));
}

export function fetchOrderMargins(ids: readonly string[], signal?: AbortSignal): Promise<OrderMarginSummary[]> {
  return unwrap(api.GET("/api/v1/finance/orders/margins", { params: { query: { order_id: [...ids] } }, signal }));
}

export const useInvoiceSeries = () => useQuery({ queryKey: invoiceSeriesKey(), queryFn: ({ signal }) => fetchInvoiceSeries(signal) });

/** Margins of the orders on screen; only asked for people who hold `pricing.cost.read` (each read is audited). */
export const useOrderMargins = (ids: readonly string[], enabled: boolean) =>
  useQuery({ queryKey: orderMarginsKey(ids), queryFn: ({ signal }) => fetchOrderMargins(ids, signal), enabled: enabled && ids.length > 0 });
