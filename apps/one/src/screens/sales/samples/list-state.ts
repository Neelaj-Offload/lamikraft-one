/**
 * The samples screen's URL state: the list (stage, search, page) or the overview (`?view=overview`). Plain module
 * (no "use client"): the server page parses its search params with it and the client screens build their links.
 * The old app's list state does not know the "in making" stage (December scope L1), so this one carries it.
 */

import { SAMPLES_PAGE_SIZE } from "@/features/samples/api";

type Search = Record<string, string | string[] | undefined>;
const first = (value: string | string[] | undefined) => (Array.isArray(value) ? value[0] : value);

export const SAMPLE_LIST_STATUSES = ["requested", "in_making", "dispatched", "delivered", "feedback_received", "closed", "cancelled"] as const;
export type SampleListStatus = (typeof SAMPLE_LIST_STATUSES)[number];
export type SamplesView = "list" | "overview";

export interface SamplesState {
  view: SamplesView;
  q: string;
  status: SampleListStatus | null;
  offset: number;
}

export function samplesStateFrom(search: Search): SamplesState {
  const raw = Number.parseInt(first(search.offset) ?? "0", 10);
  return {
    view: first(search.view) === "overview" ? "overview" : "list",
    q: (first(search.q) ?? "").slice(0, 200),
    status: SAMPLE_LIST_STATUSES.find((candidate) => candidate === first(search.status)) ?? null,
    offset: Number.isFinite(raw) && raw > 0 ? raw - (raw % SAMPLES_PAGE_SIZE) : 0,
  };
}

export function samplesHref(state: Partial<SamplesState>): string {
  if (state.view === "overview") return "/sales/samples?view=overview";
  const query = new URLSearchParams();
  if (state.q?.trim()) query.set("q", state.q.trim());
  if (state.status) query.set("status", state.status);
  if (state.offset) query.set("offset", String(state.offset));
  const search = query.toString();
  return search ? `/sales/samples?${search}` : "/sales/samples";
}

export function samplesKey(state: SamplesState): string {
  return `${state.view}|${state.q}|${state.status ?? ""}|${state.offset}`;
}
