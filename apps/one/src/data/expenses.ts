/**
 * Reimbursements and the profit and loss (December 2026, lane L6; backend/app/modules/expenses and finance/pnl.py):
 * - GET   /api/v1/expenses/options                       categories and currencies for a new claim
 * - GET   /api/v1/expenses/claims?mine=&status=          claims the caller may read, with capabilities
 * - POST  /api/v1/expenses/claims                        a new claim (draft, or submitted with `submit: true`)
 * - POST  /api/v1/expenses/claims/{id}/transitions       submit, approve, reject (reason), pay
 * - GET   /api/v1/finance/pnl?from=&to=&currency=        the profit and loss by month
 */

import { useQuery } from "@tanstack/react-query";
import { api, createIdempotencyKey, idempotencyHeaders, requestUntyped, type ApiClient } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";

type S = components["schemas"];
export type Claim = S["ClaimRead"];
export type ClaimOptions = S["ClaimOptions"];
export type ClaimPage = S["Page_ClaimRead_"];
export type PnlReport = S["PnlReport"];
export type PnlRow = S["PnlRow"];
export type ClaimStatus = "draft" | "submitted" | "approved" | "rejected" | "paid";
export type ClaimAction = "submit" | "approve" | "reject" | "pay";

const BASE = "/api/v1/expenses";

export const expenseKeys = {
  all: () => ["expenses"] as const,
  options: () => ["expenses", "options"] as const,
  claims: (filter: ClaimFilter) => ["expenses", "claims", filter] as const,
  pnl: (range: PnlRange) => ["finance", "pnl", range] as const,
};

export interface ClaimFilter {
  mine: boolean;
  /** One status, or every status when null. */
  status: ClaimStatus | null;
  offset: number;
}

export const CLAIM_PAGE_SIZE = 25;

export function useClaimOptions(enabled = true) {
  return useQuery({
    queryKey: expenseKeys.options(),
    queryFn: ({ signal }) => requestUntyped<ClaimOptions>(api, "get", `${BASE}/options`, { signal }),
    enabled,
  });
}

export function useClaims(filter: ClaimFilter, enabled = true) {
  return useQuery({
    queryKey: expenseKeys.claims(filter),
    queryFn: ({ signal }) =>
      requestUntyped<ClaimPage>(api, "get", `${BASE}/claims`, {
        params: { query: { mine: filter.mine, status: filter.status ?? undefined, limit: CLAIM_PAGE_SIZE, offset: filter.offset } },
        signal,
      }),
    enabled,
  });
}

export interface NewClaim {
  expense_date: string;
  category: string;
  amount: string;
  currency: string;
  description: string;
  receipt_file_id: string | null;
  submit: boolean;
}

export function createClaim(body: NewClaim, client: ApiClient = api) {
  return requestUntyped<Claim>(client, "post", `${BASE}/claims`, { body, headers: idempotencyHeaders(createIdempotencyKey()) });
}

export function transitionClaim(
  claim: Pick<Claim, "id" | "version">,
  action: ClaimAction,
  extra: { reason?: string; payment_reference?: string } = {},
  client: ApiClient = api,
) {
  return requestUntyped<Claim>(client, "post", `${BASE}/claims/${encodeURIComponent(claim.id)}/transitions` as `/api/v1/${string}`, {
    body: { action, expected_version: claim.version, ...extra },
    headers: idempotencyHeaders(createIdempotencyKey()),
  });
}

/** Stores a receipt photo or PDF through platform/files and returns its id. */
export async function storeReceipt(file: File, client: ApiClient = api): Promise<string> {
  const form = new FormData();
  form.append("file", file, file.name);
  const purpose = /^image\/(png|jpeg|gif|webp)$/.test(file.type) ? "image" : "document";
  const stored = await requestUntyped<{ id: string }>(client, "post", "/api/v1/files", { params: { query: { purpose } }, body: form });
  return stored.id;
}

// ---------------------------------------------------------------------------------------------
// Profit and loss

export interface PnlRange {
  /** First month, `YYYY-MM`. */
  from: string;
  /** Last month, `YYYY-MM`. */
  to: string;
  currency: string | null;
}

export function useProfitAndLoss(range: PnlRange) {
  return useQuery({
    queryKey: expenseKeys.pnl(range),
    queryFn: ({ signal }) =>
      requestUntyped<PnlReport>(api, "get", "/api/v1/finance/pnl", {
        params: { query: { from: firstDay(range.from), to: lastDay(range.to), currency: range.currency ?? undefined } },
        signal,
      }),
  });
}

const MONTH = /^(\d{4})-(0[1-9]|1[0-2])$/;

/** `2026-10` → `2026-10-01`. */
export function firstDay(month: string): string {
  return `${month}-01`;
}

/** `2026-02` → `2026-02-28`: the last calendar day, computed on the calendar (no time zones involved). */
export function lastDay(month: string): string {
  const match = MONTH.exec(month);
  if (!match) throw new Error(`not a month: ${month}`);
  const year = Number(match[1]);
  const m = Number(match[2]);
  const days = new Date(Date.UTC(year, m, 0)).getUTCDate();
  return `${month}-${String(days).padStart(2, "0")}`;
}

export function isMonth(value: string | null | undefined): value is string {
  return typeof value === "string" && MONTH.test(value);
}

/** Months between two `YYYY-MM` keys, both included (0 when `to` is before `from`). */
export function monthSpan(from: string, to: string): number {
  const [fy, fm] = from.split("-").map(Number) as [number, number];
  const [ty, tm] = to.split("-").map(Number) as [number, number];
  return Math.max(0, (ty - fy) * 12 + (tm - fm) + 1);
}

/** The month `n` months before `month` (negative `n` moves forward). */
export function shiftMonth(month: string, n: number): string {
  const [y, m] = month.split("-").map(Number) as [number, number];
  const index = y * 12 + (m - 1) - n;
  const year = Math.floor(index / 12);
  return `${String(year).padStart(4, "0")}-${String((index % 12) + 1).padStart(2, "0")}`;
}

/** The P&L range from the URL: valid months, `from` not after `to`, at most 24 months; else the last six months. */
export function pnlRangeFrom(params: { from?: string | null; to?: string | null; currency?: string | null }, currentMonth: string): PnlRange {
  const to = isMonth(params.to) ? params.to : currentMonth;
  const from = isMonth(params.from) ? params.from : shiftMonth(to, 5);
  const span = monthSpan(from, to);
  const currency = params.currency && /^[A-Z]{3}$/.test(params.currency) ? params.currency : null;
  if (span < 1 || span > 24) return { from: shiftMonth(to, 5), to, currency };
  return { from, to, currency };
}

/** `2026-10` → "Oct 2026" in the reader's locale. */
export function monthLabel(month: string, locale: string, style: "short" | "long" = "short"): string {
  const [y, m] = month.split("-").map(Number) as [number, number];
  return new Intl.DateTimeFormat(locale, { month: style, year: "numeric", timeZone: "UTC" }).format(new Date(Date.UTC(y, m - 1, 1)));
}

// ---------------------------------------------------------------------------------------------
// Words

export const CLAIM_STATUS: Record<ClaimStatus, { label: string; tone: "neutral" | "amber" | "cobalt" | "leaf" | "ember" }> = {
  draft: { label: "Draft", tone: "neutral" },
  submitted: { label: "Waiting for approval", tone: "amber" },
  approved: { label: "Approved, to pay", tone: "cobalt" },
  rejected: { label: "Rejected", tone: "ember" },
  paid: { label: "Paid", tone: "leaf" },
};

export function claimStatus(status: string) {
  return CLAIM_STATUS[status as ClaimStatus] ?? { label: status, tone: "neutral" as const };
}
