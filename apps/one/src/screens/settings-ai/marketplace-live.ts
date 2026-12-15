/**
 * The Live switch for marketplace channels on Settings › Integrations (pure, tested). The server stays the only gate:
 * PATCH /api/v1/marketplaces/channels/{id} refuses Live without the platform's keys. This only decides which control
 * to render, so no dead button is shown (AGENTS rule 7). Spec: docs/superpowers/specs/2026-12-14-marketplace-catalogue-go-live-design.md §4
 */

import type { Channel } from "~/data/marketplaces";
import { LIVE_KINDS, liveReadiness } from "~/screens/sales/marketplaces/readiness";

type SwitchInput = Pick<Channel, "kind" | "mode" | "live_available" | "capabilities">;

export type LiveSwitch = { label: "Turn on Live"; mode: "live" } | { label: "Switch to Demo"; mode: "demo" };

/**
 * The action a manager may take (the same `manage` capability the channel page uses for its mode button), or null:
 * no permission, no live connection for the platform, or its keys are not set on the server yet.
 */
export function liveSwitch(channel: SwitchInput): LiveSwitch | null {
  if (channel.capabilities.manage?.allowed !== true) return null;
  // A Live channel can always go back to Demo, even if its keys have since been removed.
  if (channel.mode === "live") return { label: "Switch to Demo", mode: "demo" };
  if (LIVE_KINDS.has(channel.kind) && channel.live_available) return { label: "Turn on Live", mode: "live" };
  return null;
}

export type KeyStatus = { tone: "ready" | "waiting" | "none"; label: "Live credentials set" | "Waiting for API keys" | "No live connection yet" };

/** Whether the server holds the platform's keys (a yes/no from the API, never the values); Pepperfry and the website have no live connection. */
export function keyStatus(channel: Pick<Channel, "kind" | "live_available">): KeyStatus {
  const readiness = liveReadiness(channel);
  if (!readiness) return { tone: "none", label: "No live connection yet" };
  return { tone: readiness.ready ? "ready" : "waiting", label: readiness.label };
}
