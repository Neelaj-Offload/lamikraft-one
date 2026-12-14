/**
 * Live readiness of a marketplace channel (pure, tested): whether the server holds the platform's API keys (a
 * yes/no from the API, never the values), what the Demo banner says, and which listings cannot be sent yet.
 * Runbook: docs/runbooks/marketplace-live.md
 */

/** Platforms with a live adapter: Live needs their API credentials on the server. */
export const LIVE_KINDS: ReadonlySet<string> = new Set(["amazon", "flipkart"]);

/** What the platform calls the listing id kept in ``external_id``. */
export const EXTERNAL_ID_LABEL: Readonly<Record<string, string>> = { amazon: "ASIN", flipkart: "FSN" };

const PLATFORM_API: Readonly<Record<string, string>> = { amazon: "Amazon Selling Partner API", flipkart: "Flipkart Seller API" };

/**
 * Why there are no channels yet: the company has no active warehouse. Those who may add one (management and
 * operations, `inventory.warehouse.manage`) are sent to the Warehouses screen; everyone else is told whom to ask.
 */
export function noWarehouseText(canManageWarehouses: boolean): string {
  const lead = "Add the warehouse your online orders ship from; Amazon, Flipkart, Pepperfry and Website then appear here in Demo mode.";
  return canManageWarehouses
    ? `${lead} You can add it on the Warehouses screen.`
    : `${lead} Warehouses are added by management or operations, so ask them to add it.`;
}

export type Readiness = { ready: boolean; label: "Live credentials set" | "Waiting for API keys" } | null;

export function liveReadiness(channel: { kind: string; live_available: boolean }): Readiness {
  if (!LIVE_KINDS.has(channel.kind)) return null;
  return channel.live_available ? { ready: true, label: "Live credentials set" } : { ready: false, label: "Waiting for API keys" };
}

export function demoBannerText(channel: { kind: string; live_available: boolean; name: string }): string {
  if (!LIVE_KINDS.has(channel.kind)) return ` There is no live connection for ${channel.name} yet, so it stays in Demo.`;
  return channel.live_available
    ? " The live credentials are set on the server: you can switch this channel to Live."
    : ` Live is waiting for the ${PLATFORM_API[channel.kind]} keys; once they are set on the server you can switch this channel to Live.`;
}

/** Active, push-enabled listings the platform cannot be sent stock for yet (no FSN, no product type). */
export function blockedListings<T extends { is_active: boolean; push_stock: boolean; push_blocker?: string | null }>(listings: readonly T[]): T[] {
  return listings.filter((l) => l.is_active && l.push_stock && Boolean(l.push_blocker));
}
