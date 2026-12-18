"use client";

/**
 * The company's billing entities (the `billing_entities` setting: e.g. Crown for export, Panel Art for domestic), as
 * options for the screens that issue or filter by them: purchase-order payables and challans (meeting of 2026-12-08).
 * Every member may read the setting; an empty list means the company issues documents as itself.
 */

import { useSetting } from "~/data/settings-ai";

export interface EntityOption {
  code: string;
  name: string;
  isDefault: boolean;
}

/** The entities in a `billing_entities` setting value, in their configured order (malformed items are skipped). */
export function entitiesFrom(value: unknown): EntityOption[] {
  const list = value && typeof value === "object" && "entities" in value ? (value as { entities: unknown }).entities : null;
  if (!Array.isArray(list)) return [];
  return list.flatMap((item) => {
    if (!item || typeof item !== "object") return [];
    const { code, name, is_default: isDefault } = item as { code?: unknown; name?: unknown; is_default?: unknown };
    return typeof code === "string" && typeof name === "string" ? [{ code, name, isDefault: isDefault === true }] : [];
  });
}

export function useBillingEntities(enabled = true): { options: EntityOption[]; loading: boolean } {
  const query = useSetting("billing_entities", enabled);
  return { options: entitiesFrom(query.data?.value), loading: query.isPending && enabled };
}
