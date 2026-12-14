"use client";

import { useQueryClient } from "@tanstack/react-query";
import type { Route } from "next";
import { useEffect } from "react";
import { useSession } from "@/lib/session/context";
import { marketplaceKeys, useChannels, useMarketplaceSetup, type Channel } from "~/data/marketplaces";
import { WAREHOUSE_MANAGE } from "~/data/stock";
import { Page, PageHeader } from "~/shell/page";
import { ErrorBlock } from "~/shell/states";
import { Badge, ButtonLink, DateText, EmptyState, GlassPanel, Skeleton, TextLink } from "~/ui";
import { liveReadiness, noWarehouseText } from "./readiness";

export const CHANNEL_HINT: Record<string, string> = {
  amazon: "Amazon Seller Central (Selling Partner API)",
  flipkart: "Flipkart Seller Hub",
  pepperfry: "Pepperfry",
  website: "The Lamikraft website",
};

export function ModeBadge({ channel }: { channel: Pick<Channel, "mode" | "is_active"> }) {
  if (!channel.is_active) return <Badge>Off</Badge>;
  return channel.mode === "live" ? (
    <Badge tone="leaf" dot>
      Live
    </Badge>
  ) : (
    <Badge tone="gold" icon="sparkles">
      Demo
    </Badge>
  );
}

/** Whether the server holds the platform's live credentials (a yes/no from the API, never the values). */
export function LiveReadiness({ channel }: { channel: Pick<Channel, "kind" | "live_available"> }) {
  const readiness = liveReadiness(channel);
  if (!readiness) return null;
  return readiness.ready ? (
    <Badge tone="leaf" icon="key" size="sm">
      {readiness.label}
    </Badge>
  ) : (
    <Badge icon="clock" size="sm">
      {readiness.label}
    </Badge>
  );
}

/** No channel exists: say why (the company has no active warehouse yet) instead of an empty grid. */
function NoChannels() {
  const setup = useMarketplaceSetup(true);
  const queryClient = useQueryClient();
  const canAddWarehouse = useSession().permissionKeys.has(WAREHOUSE_MANAGE);
  const created = (setup.data?.channel_count ?? 0) > 0;
  useEffect(() => {
    // a warehouse was added since the list loaded: the channels now exist, so show them
    if (created) void queryClient.invalidateQueries({ queryKey: marketplaceKeys.channels() });
  }, [created, queryClient]);
  if (setup.isPending) {
    return (
      <GlassPanel padding="lg">
        <Skeleton width="50%" height={24} />
      </GlassPanel>
    );
  }
  if (setup.isError) return <ErrorBlock error={setup.error} what="Marketplaces" onRetry={() => void setup.refetch()} />;
  return (
    <GlassPanel padding="lg" className="rise">
      {setup.data.has_active_warehouse ? (
        <EmptyState icon="globe" title="Setting up the channels" text="Amazon, Flipkart, Pepperfry and Website are being added in Demo mode." />
      ) : (
        <EmptyState
          icon="warehouse"
          title="No warehouse to ship from yet"
          text={noWarehouseText(canAddWarehouse)}
          actions={
            canAddWarehouse ? (
              <ButtonLink href={"/operations/inventory/warehouses" as Route} variant="secondary" iconLeft="plus">
                Add a warehouse
              </ButtonLink>
            ) : undefined
          }
        />
      )}
    </GlassPanel>
  );
}

/** Where online sales come from: each platform's orders take stock out, and stock is pushed back to it. */
export function MarketplaceChannels() {
  const query = useChannels();
  return (
    <Page>
      <PageHeader
        eyebrow="Sales"
        title="Marketplaces"
        lead="Orders on Amazon, Flipkart, Pepperfry and the website take their stock out here, and each platform gets the free quantity back."
      />
      {query.isError ? (
        <ErrorBlock error={query.error} what="Marketplaces" onRetry={() => void query.refetch()} />
      ) : query.data?.length === 0 ? (
        <NoChannels />
      ) : (
        <div className="grid min-w-0 grid-cols-1 gap-5 md:grid-cols-2">
          {(query.data ?? [null, null, null, null]).map((channel, index) =>
            channel ? (
              <GlassPanel key={channel.id} padding="lg" interactive className="rise flex flex-col gap-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex min-w-0 flex-col gap-1">
                    <TextLink href={`/sales/marketplaces/${channel.id}` as Route} className="t-h3 text-ink">
                      {channel.name}
                    </TextLink>
                    <p className="t-caption text-ink-3">{CHANNEL_HINT[channel.kind]}</p>
                  </div>
                  <span className="flex flex-col items-end gap-1">
                    <ModeBadge channel={channel} />
                    <LiveReadiness channel={channel} />
                  </span>
                </div>
                <p className="t-body-sm text-ink-2">
                  {channel.listing_count} {channel.listing_count === 1 ? "product mapped" : "products mapped"} · ships from {channel.warehouse_code}
                </p>
                <p className="t-body-sm text-ink-3">
                  {channel.last_synced_at ? (
                    <>
                      Last synced <DateText value={channel.last_synced_at} style="relative" />
                    </>
                  ) : (
                    "Not synced yet"
                  )}
                </p>
                {channel.attention_count > 0 || channel.low_stock_count > 0 ? (
                  <div className="flex flex-wrap gap-2">
                    {channel.attention_count > 0 ? (
                      <Badge tone="amber" icon="alert">
                        {channel.attention_count} {channel.attention_count === 1 ? "order needs" : "orders need"} attention
                      </Badge>
                    ) : null}
                    {channel.low_stock_count > 0 ? (
                      <Badge tone="ember" icon="pause">
                        {channel.low_stock_count} low on stock
                      </Badge>
                    ) : null}
                  </div>
                ) : null}
              </GlassPanel>
            ) : (
              <GlassPanel key={index} padding="lg">
                <Skeleton width="50%" height={24} />
              </GlassPanel>
            ),
          )}
        </div>
      )}
    </Page>
  );
}
