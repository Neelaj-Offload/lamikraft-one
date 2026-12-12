/**
 * Purchasing additions of December 2026 (backend/app/modules/procurement, lane L4), typed from the generated schema:
 * - GET   /api/v1/procurement/purchase-orders?billing_entity_code=   the list narrowed to one billing entity
 * - GET   /api/v1/procurement/purchase-orders/entity-totals           count and totals per entity and for All
 * - PATCH /api/v1/procurement/purchase-orders/{po}/lines/{line}       a draft line's description and photo
 * - POST  /api/v1/procurement/vendor-payments                          record a payment (bills and advances)
 * - GET   /api/v1/procurement/payables                                 bills by step, advances, step totals
 * Photos go up through POST /api/v1/files first (purpose image), as product media do.
 * Every command sends an Idempotency-Key. Keys start with "procurement", so purchasing commands refresh them.
 */

import { fetchPurchaseOrders, PAGE_SIZE, PO_STATUSES } from "@/features/procurement/api";
import { api, idempotencyHeaders, unwrap, type ApiClient } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";

type S = components["schemas"];
export type PoEntityTotals = S["PoEntityTotals"];
export type EntityTotals = S["EntityTotals"];
export type CurrencyTotal = S["CurrencyTotal"];
export type BillingEntityBrief = S["BillingEntityBrief"];
export type BillingEntityRead = S["BillingEntityRead"];
export type LinePhoto = S["LinePhoto"];
export type PayablesPage = S["PayablesPage"];
export type PayableRow = S["PayableRow"];
export type PayableStep = S["PayableStep"];
export type PaymentMode = S["PaymentMode"];
export type VendorPaymentRead = S["VendorPaymentRead"];
export type BillPayment = S["BillPaymentRead"];

export const PAYABLE_STEPS = ["to_approve", "to_pay", "part_paid", "paid", "advances"] as const satisfies readonly PayableStep[];
export const PAYMENT_MODES = ["bank_transfer", "cheque", "upi", "cash", "other"] as const satisfies readonly PaymentMode[];
export const PAYABLES_PAGE_SIZE = 25;

const pick = <T extends string>(values: readonly T[], value: string | null | undefined): T[] | undefined => {
  const found = values.find((v) => v === value);
  return found ? [found] : undefined;
};

export const purchasingKeys = {
  entityTotals: (params: Record<string, unknown>) => ["procurement", "entity-totals", params] as const,
  ordersByEntity: (params: Record<string, unknown>) => ["procurement", "orders", "by-entity", params] as const,
  payables: (params: Record<string, unknown>) => ["procurement", "payables", params] as const,
};

// ---- purchase orders by billing entity -----------------------------------------------------------------------------
export interface PoFilters {
  q: string;
  status: string | null;
  overdue: boolean;
  offset: number;
  entity: string | null;
}

export function fetchOrdersByEntity(state: PoFilters, signal?: AbortSignal, client: ApiClient = api) {
  if (!state.entity) return fetchPurchaseOrders(state, signal, client);
  return unwrap(
    client.GET("/api/v1/procurement/purchase-orders", {
      params: {
        query: {
          q: state.q.trim() || undefined,
          status: pick(PO_STATUSES, state.status),
          overdue: state.overdue || undefined,
          billing_entity_code: state.entity,
          limit: PAGE_SIZE,
          offset: state.offset,
        },
      },
      signal,
    }),
  );
}

export function fetchEntityTotals(state: Omit<PoFilters, "entity" | "offset">, signal?: AbortSignal, client: ApiClient = api): Promise<PoEntityTotals> {
  return unwrap(
    client.GET("/api/v1/procurement/purchase-orders/entity-totals", {
      params: { query: { q: state.q.trim() || undefined, status: pick(PO_STATUSES, state.status), overdue: state.overdue || undefined } },
      signal,
    }),
  );
}

// ---- a draft line's description and photo --------------------------------------------------------------------------
export interface LineDetailsChange {
  description?: string | null;
  photo_file_id?: string | null;
}

export function updatePoLine(poId: string, line: { id: string; version: number }, change: LineDetailsChange, key: string, client: ApiClient = api) {
  return unwrap(
    client.PATCH("/api/v1/procurement/purchase-orders/{po_id}/lines/{line_id}", {
      params: { path: { po_id: poId, line_id: line.id } },
      body: { expected_version: line.version, ...change },
      headers: idempotencyHeaders(key),
    }),
  );
}

// ---- vendor payments and payables ----------------------------------------------------------------------------------
export interface PaymentDraft {
  vendorPartyId: string;
  amount: string;
  mode: PaymentMode;
  paymentDate: string | null;
  reference: string;
  note: string;
  target: { kind: "bill"; id: string } | { kind: "order"; id: string };
}

/** One payment against one bill or one order (the screens record them one at a time). */
export function recordPayment(draft: PaymentDraft, key: string, client: ApiClient = api): Promise<VendorPaymentRead> {
  return unwrap(
    client.POST("/api/v1/procurement/vendor-payments", {
      body: {
        vendor_party_id: draft.vendorPartyId,
        amount: draft.amount,
        mode: draft.mode,
        payment_date: draft.paymentDate,
        reference: draft.reference.trim() || null,
        note: draft.note.trim() || null,
        allocations: [draft.target.kind === "bill" ? { vendor_bill_id: draft.target.id, amount: draft.amount } : { purchase_order_id: draft.target.id, amount: draft.amount }],
      },
      headers: idempotencyHeaders(key),
    }),
  );
}

export interface PayablesFilters {
  step: PayableStep;
  entity: string | null;
  vendor: string | null;
  offset: number;
}

export function fetchPayables(state: PayablesFilters, signal?: AbortSignal, client: ApiClient = api): Promise<PayablesPage> {
  return unwrap(
    client.GET("/api/v1/procurement/payables", {
      params: {
        query: {
          step: state.step,
          billing_entity_code: state.entity ?? undefined,
          vendor_party_id: state.vendor ?? undefined,
          limit: PAYABLES_PAGE_SIZE,
          offset: state.offset,
        },
      },
      signal,
    }),
  );
}
