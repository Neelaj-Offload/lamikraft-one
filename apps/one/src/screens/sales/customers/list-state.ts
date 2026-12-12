/**
 * The customers list's URL state: the old app's `PartyListState` plus the domestic / export market (December
 * scope L1). Plain module (no "use client"): the server page parses its search params with it and the client list
 * builds its links. Anything unknown falls back to the default.
 */

import { partyListHref, partyListKey, partyListParams, partyListStateFrom, type PartyListState } from "@/features/parties/list-state";
import { partyListQuery } from "@/features/parties/api";
import { queryKeys } from "@/lib/api/query-keys";
import type { Market } from "~/data/leads";
import { MARKETS } from "../leads/labels";

type Search = Record<string, string | string[] | undefined>;
const first = (value: string | string[] | undefined) => (Array.isArray(value) ? value[0] : value);

export interface CustomerListState extends PartyListState {
  market: Market | null;
}

export function customerListStateFrom(search: Search): CustomerListState {
  const raw = first(search.market);
  return { ...partyListStateFrom(search), market: MARKETS.find((market) => market === raw) ?? null };
}

export function customerListHref(state: Partial<CustomerListState>): string {
  const base = partyListHref(state);
  if (!state.market) return base;
  return `${base}${base.includes("?") ? "&" : "?"}market=${state.market}`;
}

export function customerListKey(state: CustomerListState): string {
  return `${partyListKey(state)}|${state.market ?? ""}`;
}

/** The query string the list sends: the old list's parameters plus `market`. */
export function customerListQuery(state: CustomerListState): Record<string, string | number | boolean | undefined> {
  return { ...partyListQuery(partyListParams(state)), market: state.market ?? undefined };
}

export function customerListQueryKey(state: CustomerListState) {
  const params = partyListParams(state);
  return queryKeys.parties.list({
    q: params.q?.trim() || null,
    role: params.role,
    status: params.status,
    country_code: params.country_code,
    customer_type: params.customer_type,
    include_archived: params.include_archived,
    offset: params.offset,
    market: state.market,
  });
}
