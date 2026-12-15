import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { Channel } from "~/data/marketplaces";
import { keyStatus, liveSwitch } from "./marketplace-live";
import { MarketplaceRowView } from "./marketplaces-section";

const allowed = { manage: { allowed: true, reason_code: null } };
const denied = { manage: { allowed: false, reason_code: "permission_denied" } };

/** A channel as GET /api/v1/marketplaces/channels returns it. */
function channel(overrides: Partial<Channel> = {}): Channel {
  return {
    id: "00000000-0000-4000-8000-000000000001",
    code: "AMAZON",
    name: "Amazon India",
    kind: "amazon",
    mode: "demo",
    is_active: true,
    live_available: true,
    listing_count: 12,
    attention_count: 0,
    low_stock_count: 0,
    last_synced_at: null,
    last_sync_summary: null,
    flag_below: "5",
    pause_below: "2",
    version: 3,
    warehouse_id: "00000000-0000-4000-8000-000000000002",
    warehouse_code: "KOL",
    capabilities: allowed,
    ...overrides,
  } as Channel;
}

/** The row as the Integrations screen renders it, with the action chosen by `liveSwitch`. */
const row = (ch: Channel, error: string | null = null) => renderToStaticMarkup(<MarketplaceRowView channel={ch} action={liveSwitch(ch)} error={error} />);

describe("the Live switch on Settings › Integrations", () => {
  it("offers Turn on Live to a manager when a Demo channel's keys are set", () => {
    const ch = channel();
    expect(liveSwitch(ch)).toEqual({ label: "Turn on Live", mode: "live" });
    const html = row(ch);
    expect(html).toContain("<button");
    expect(html).toContain("Turn on Live");
    expect(html).toContain("Live credentials set");
    expect(html).toContain("12 products mapped");
  });

  it("shows Waiting for API keys and no button when the keys are missing", () => {
    const ch = channel({ kind: "flipkart", name: "Flipkart", live_available: false });
    expect(liveSwitch(ch)).toBeNull();
    const html = row(ch);
    expect(html).toContain("Waiting for API keys");
    expect(html).not.toContain("<button");
  });

  it("offers Switch to Demo on a Live channel", () => {
    const ch = channel({ mode: "live", last_synced_at: "2026-10-12T03:25:00Z" });
    expect(liveSwitch(ch)).toEqual({ label: "Switch to Demo", mode: "demo" });
    const html = row(ch);
    expect(html).toContain("Switch to Demo");
    expect(html).not.toContain("Turn on Live");
    expect(html).toContain("last synced");
  });

  it("shows no switch for Pepperfry or the website, only that there is no live connection", () => {
    for (const ch of [
      channel({ kind: "pepperfry", name: "Pepperfry", live_available: false }),
      channel({ kind: "website", name: "Website", live_available: true }),
    ]) {
      expect(liveSwitch(ch)).toBeNull();
      expect(keyStatus(ch)).toEqual({ tone: "none", label: "No live connection yet" });
      const html = row(ch);
      expect(html).toContain("No live connection yet");
      expect(html).not.toContain("<button");
    }
  });

  it("shows no buttons to someone who may not manage channels", () => {
    for (const ch of [channel({ capabilities: denied }), channel({ mode: "live", capabilities: denied }), channel({ capabilities: {} })]) {
      expect(liveSwitch(ch)).toBeNull();
      expect(row(ch)).not.toContain("<button");
    }
    // the key status is still shown
    expect(row(channel({ capabilities: denied }))).toContain("Live credentials set");
  });

  it("shows the server's reason on the row when the switch is refused", () => {
    const html = row(channel(), "Live mode needs the platform's credentials in the server environment");
    expect(html).toContain("Amazon India was not changed.");
    expect(html).toContain("credentials in the server environment");
  });
});
