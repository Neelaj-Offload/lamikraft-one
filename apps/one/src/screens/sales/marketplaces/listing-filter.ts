/**
 * The channel page's stock filter (December scope L2): each listing carries the state of its last push
 * (ok / low_stock / paused_low_stock, null before the first push). Plain module so vitest covers it.
 */

export type StockState = "ok" | "low_stock" | "paused_low_stock";
export type StockFilter = "all" | StockState;

export const STOCK_FILTERS: readonly StockFilter[] = ["all", "ok", "low_stock", "paused_low_stock"];

export const STOCK_STATE_LABEL: Record<StockState, string> = {
  ok: "In stock",
  low_stock: "Low stock",
  paused_low_stock: "Paused, low stock",
};

export const STOCK_FILTER_LABEL: Record<StockFilter, string> = { all: "All", ...STOCK_STATE_LABEL, paused_low_stock: "Paused" };

interface WithState {
  stock_state?: StockState | null;
}

export function filterListings<T extends WithState>(rows: readonly T[], filter: StockFilter): T[] {
  return filter === "all" ? [...rows] : rows.filter((row) => row.stock_state === filter);
}

/** How many listings each filter shows (listings never pushed count only under All). */
export function stockStateCounts(rows: readonly WithState[]): Record<StockFilter, number> {
  const counts: Record<StockFilter, number> = { all: rows.length, ok: 0, low_stock: 0, paused_low_stock: 0 };
  for (const row of rows) if (row.stock_state) counts[row.stock_state] += 1;
  return counts;
}
